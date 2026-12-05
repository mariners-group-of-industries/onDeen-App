import requests
from google.auth.exceptions import GoogleAuthError
from google.auth.transport import requests as google_requests
from google.oauth2 import id_token
from app.utils.custom_exception import ServiceError
from app.repositories.user import user
from app.repositories.membership import MembershipRepository
from jwt.algorithms import RSAAlgorithm
import hashlib
import hmac
import jwt
import os
import time



def _configured_ids(list_key, *single_keys):
    """Collect allowed token audiences from a comma-separated list plus single-value keys."""
    ids = [value.strip() for value in os.getenv(list_key, '').split(',') if value.strip()]
    for key in single_keys:
        value = (os.getenv(key) or '').strip()
        if value and value not in ids:
            ids.append(value)
    return ids


REGISTRATION_TICKET_AUDIENCE = 'ondeen-social-registration'
REGISTRATION_TICKET_TTL_SECONDS = 60 * 60


def _registration_ticket_key():
    # Derived from, but never equal to, the login-token secret, so a ticket can't
    # pass as a login token and a login token can't pass as a ticket.
    secret = (os.getenv('JWT_SECRET_KEY') or '').encode()
    if not secret:
        raise ServiceError('Social registration is not configured')
    return hmac.new(secret, b'ondeen-social-registration-ticket', hashlib.sha256).digest()


class SocialService:

    PROVIDER_ALIASES = {'google': 'google', 'google2': 'google', 'apple': 'apple'}

    @staticmethod
    def issue_registration_ticket(identity, role_type):
        """
        Sign a short-lived ticket for a verified identity that has no account yet.
        Apple tokens expire after 10 minutes, which is shorter than the sign-up form,
        so registration accepts this ticket instead of the provider's token.
        """
        now = int(time.time())
        claims = {
            'aud': REGISTRATION_TICKET_AUDIENCE,
            'iat': now,
            'exp': now + REGISTRATION_TICKET_TTL_SECONDS,
            'sub': identity['sub'],
            'provider': identity['provider'],
            'role_type': int(role_type),
            'email': identity['email'],
            'email_verified': bool(identity['email_verified']),
        }
        return jwt.encode(claims, _registration_ticket_key(), algorithm='HS256')

    @staticmethod
    def verify_registration_identity(provider, token, role_type):
        """
        Identity for a registration request: either a ticket from issue_registration_ticket
        or a fresh provider token. Raises ServiceError if neither verifies.
        """
        provider = SocialService.normalize_provider(provider)
        if not provider:
            raise ServiceError('Unsupported social provider')
        if isinstance(token, str) and token:
            try:
                claims = jwt.decode(
                    token,
                    key=_registration_ticket_key(),
                    algorithms=['HS256'],
                    audience=REGISTRATION_TICKET_AUDIENCE,
                    options={'require': ['exp', 'aud', 'sub']},
                )
            except jwt.ExpiredSignatureError:
                raise ServiceError('Your sign-in has expired. Please sign in again.')
            except jwt.InvalidTokenError:
                claims = None
            if claims is not None:
                if claims.get('provider') != provider or claims.get('role_type') != int(role_type):
                    raise ServiceError('Social sign-in does not match this registration')
                return {
                    'provider': provider,
                    'sub': claims['sub'],
                    'email': claims.get('email'),
                    'email_verified': bool(claims.get('email_verified')),
                    'first_name': '', 'last_name': '', 'name': '', 'picture': None,
                }
        return SocialService.verify_identity(provider, token)

    @staticmethod
    def normalize_provider(provider):
        """Map a client-sent provider name to 'google' or 'apple' (None if unsupported)."""
        return SocialService.PROVIDER_ALIASES.get(str(provider or '').strip().lower())

    @staticmethod
    def verify_identity(provider, token):
        """
        Verify a Google or Apple ID token and return the identity it proves.
        Every caller must take the social ID and email from here, never from the request body.
        """
        provider = SocialService.normalize_provider(provider)
        if provider == 'google':
            info = SocialService.verify_google_token(token)
            name = info.get('name') or ''
            name_parts = name.split(' ', 1)
            return {
                'provider': 'google',
                'sub': info['sub'],
                'email': info['email'],
                'email_verified': True,
                'first_name': info.get('given_name') or (name_parts[0] if name_parts else ''),
                'last_name': info.get('family_name') or (name_parts[1] if len(name_parts) > 1 else ''),
                'name': name,
                'picture': info.get('picture'),
            }
        if provider == 'apple':
            info = SocialService.verify_apple_id_token(token)
            email = info.get('email') or None
            # Apple sends email_verified as either a bool or the string "true".
            verified = str(info.get('email_verified', '')).lower() == 'true'
            return {
                'provider': 'apple',
                'sub': info['sub'],
                'email': email,
                'email_verified': bool(email) and verified,
                # Apple never puts the user's name in the token; the app sends it separately.
                'first_name': '',
                'last_name': '',
                'name': '',
                'picture': None,
            }
        raise ServiceError('Unsupported social provider')

    @staticmethod
    def verify_google_token(id_token_str):
        """
        Verify the user's Google ID token and return the decoded information.
        :param id_token_str: str - The ID token received from Google login
        :return: dict - Decoded ID token data
        :raises: ServiceError - if the token verification fails
        """

        client_ids = _configured_ids(
            'GOOGLE_OAUTH_CLIENT_IDS',
            'GOOGLE_ANDROID_CLIENT_ID', 'GOOGLE_IOS_CLIENT_ID', 'GOOGLE_WEB_CLIENT_ID',
        )

        if not client_ids:
            raise ServiceError('Google OAuth client IDs are not configured')
        if not id_token_str or not isinstance(id_token_str, str):
            raise ServiceError('Google ID token is required')
        
        try:
            # Verify the token
            id_info = id_token.verify_oauth2_token(id_token_str, google_requests.Request())
            
            # Check if the audience matches either Android or iOS CLIENT_ID
            if id_info['aud'] not in client_ids:
                raise ServiceError(f"Token has wrong audience: {id_info['aud']}")

            # Accounts are matched by email, so an unverified one proves nothing.
            if id_info.get('email_verified') is not True or not id_info.get('email'):
                raise ServiceError('Google email is not verified')
            
            return id_info
        
        except (ValueError, GoogleAuthError) as e:
            raise ServiceError(f'Invalid token {e}')
    
    @staticmethod
    def extract_user_data(id_info, provider, id_token_str):

        """
        Extract user profile information from the decoded Google ID token.
        :param id_info: dict - The decoded ID token information
        :param provider: str - The provider name (e.g., 'google')
        :param id_token_str: str - The ID token received from Google login
        :return: dict - User profile data or registration status
        """
        # Extract user profile data
        user_data = {
            'social_id': id_info['sub'],  # 'sub' is the unique Google ID for the user
            'first_name': id_info.get('given_name'),
            'last_name': id_info.get('family_name'),
            'email_id': id_info.get('email'),
            'profile_image': id_info.get('picture'),
            'provider': provider,
            # Registration needs a credential that outlives the sign-up form.
            'social_access_token': SocialService.issue_registration_ticket(
                {'sub': id_info['sub'], 'provider': 'google',
                 'email': id_info.get('email'), 'email_verified': True}, 2),
        }
        
        if user_data['social_id'] is not None:
            # Check if the user is already registered using the social ID
            social_data = user.check_social_id(user_data['social_id'], provider, 2)
            
            if social_data is not None:
                response_data = SocialService.get_response_data(social_data.user_id)
            
                return response_data
            else:
                email = user.email_check(user_data['email_id'],2)
                if email is not None:
                    user.add_user_by_social_id(user_data['social_id'],user_data['social_access_token'],user_data['provider'],email.id)
                    response_data = SocialService.get_response_data(email.id)
                    return response_data  
        
            return user_data
    
    @staticmethod
    def google_user_profile(id_token_str, provider):
        """
        Verify and decode the user's ID token to fetch the profile data from Google.
        :param id_token_str: str - The ID token received from Google login
        :param provider: str - The provider name (e.g., 'google')
        :return: dict - User profile information from Google
        :raises: ServiceError - if the token verification fails
        """
        # Step 1: Verify the token and get the decoded information
        id_info = SocialService.verify_google_token(id_token_str)
        
        # Step 2: Extract user data based on the decoded token
        return SocialService.extract_user_data(id_info, provider, id_token_str)
    
    
    
    FacebookFIELDS = 'id,first_name,last_name,email,picture'

    @staticmethod
    def facebook_user_profile(access_token,provider):
        """
        Fetch the user's profile data from Facebook Graph API using the access token.
        :param access_token: str - The OAuth access token received from Facebook login
        :return: dict - User profile information from Facebook
        :raises: ServiceError - if the request fails
        """
        params = {
            'fields': SocialService.FacebookFIELDS,
            'access_token': access_token
        }

       
        response = requests.get(os.getenv('GRAPH_API_URL'), params=params)
        response_data = response.json()

        if response.status_code != 200:
            raise ServiceError(f"Failed to fetch user profile from Facebook: {response_data.get('error', {}).get('message')}")

        # Extracting required fields
        user_data = {
            'id': response_data.get('id'),
            'first_name': response_data.get('first_name'),
            'last_name': response_data.get('last_name'),
            'email': response_data.get('email'),
            'profile_image': response_data.get('picture', {}).get('data', {}).get('url')
        }
        return user_data
    
    
    
    
    @staticmethod
    def get_apple_public_key(kid):
        """
        Fetch and cache the Apple public keys for validating the ID token.
        :param kid: str - The key ID to select the correct public key
        :return: public_key
        """
        try:
            response = requests.get(
                os.getenv('APPLE_KEYS_URL') or 'https://appleid.apple.com/auth/keys', timeout=10
            )
            response.raise_for_status()
            apple_keys = response.json()
        except (requests.RequestException, ValueError):
            raise ServiceError('Apple sign-in is temporarily unavailable')
        for key in apple_keys.get('keys', []):
            if key['kid'] == kid:
                public_key = RSAAlgorithm.from_jwk(key)
                return public_key
        raise ServiceError("Public key not found for Apple ID token.")
    
    @staticmethod
    def verify_apple_id_token(id_token_str):
        """
        Verify and decode the user's Apple ID token.
        :param id_token_str: str - The ID token received from Apple login
        :return: dict - Decoded user information from Apple ID token
        :raises: ServiceError - if the token verification fails
        """
        # Native sign-in puts the app's bundle ID in `aud`, so list one per app
        # (e.g. com.ondeen.user,com.app.ondeenorganizer).
        client_ids = _configured_ids('APPLE_CLIENT_IDS', 'APPLE_CLIENT_ID')
        if not client_ids:
            raise ServiceError('Apple client ID is not configured')
        if not id_token_str or not isinstance(id_token_str, str):
            raise ServiceError('Apple ID token is required')

        try:
            header = jwt.get_unverified_header(id_token_str)
            public_key = SocialService.get_apple_public_key(header.get('kid'))
            decoded_token = jwt.decode(
                id_token_str,
                key=public_key,
                algorithms=['RS256'],
                audience=client_ids,
                issuer='https://appleid.apple.com',
                options={"require": ["exp", "iss", "aud", "sub"]}
            )
            return decoded_token
        except jwt.ExpiredSignatureError:
            raise ServiceError("Apple ID token has expired.")
        except jwt.InvalidTokenError:
            raise ServiceError("Invalid Apple ID token.")
    
    
    
    @staticmethod
    def apple_user_profile(social_token, provider):
            
        # Never read identity from a token whose signature was not checked.
        identity = SocialService.verify_identity('apple', social_token)

        social_data = user.check_social_id(identity['sub'], 'apple', 2)
        if social_data is not None:
            return SocialService.get_response_data(social_data.user_id)

        # Same rule as Google: link an existing customer only by an email Apple has verified.
        if identity['email_verified']:
            existing = user.email_check(identity['email'], 2)
            if existing is not None:
                user.add_user_by_social_id(identity['sub'], social_token, 'apple', existing.id)
                return SocialService.get_response_data(existing.id)

        return {
            'is_register': False,
            'social_id': identity['sub'],
            'email_id': identity['email'],
            'provider': 'apple',
            'social_access_token': SocialService.issue_registration_ticket(identity, 2),
        }
    



    @staticmethod
    def get_response_data(user_id):

        profile = user.get_userby_id(user_id)
        if profile.status==1:
            access_token = user.generate_token(profile, profile.role_type, auth_method="social")
            active_membership_count = MembershipRepository.get_my_active_membership_count(user_id)          
                        # Return the registered user's profile data
            response_data = {
                'is_register': True,
                'access_token': access_token,
                'active_membership_count': active_membership_count,
                'first_name': profile.first_name,
                'last_name': profile.last_name,
                'mobile_number': profile.mobile_number,
                'country_code': profile.country_code,
                'gender': profile.gender,
                'email_id': profile.email_id,
                'profile_image': profile.profile_image
            }
        else:
            raise ServiceError('Your account has been deactivated')
        
        return response_data

        
