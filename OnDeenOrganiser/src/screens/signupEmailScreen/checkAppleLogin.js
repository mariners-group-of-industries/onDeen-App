import AsyncStorage from '@react-native-async-storage/async-storage';
import {Platform} from 'react-native';
import {organizerRegisterSocialAPI} from '../../services/authService';
import {setLoginToken} from '../../redux/slices/loginSlice';

// Apple sends the user's name and email only on the very first authorisation,
// so keep them in case registration is abandoned and retried later.
const APPLE_PROFILE_KEY = 'ondeen_organiser_apple_profile';
let appleLoginInFlight = false;

const readCachedProfile = async () => {
  try {
    return JSON.parse(await AsyncStorage.getItem(APPLE_PROFILE_KEY)) || {};
  } catch {
    return {};
  }
};

const cacheProfile = async profile => {
  try {
    const existing = await readCachedProfile();
    await AsyncStorage.setItem(
      APPLE_PROFILE_KEY,
      JSON.stringify({
        ...existing,
        ...Object.fromEntries(
          Object.entries(profile).filter(([, value]) => Boolean(value)),
        ),
      }),
    );
  } catch {
    // A missing cache only means the form starts emptier next time.
  }
};

const backendErrorMessage = response => {
  const message = response?.response?.message || '';
  if (message.includes('Repository error') || message.includes('psycopg2')) {
    return 'Apple sign-in failed. Please try again.';
  }
  return message || 'Apple sign-in failed';
};

export const handleAppleLogin = async ({
  dispatch,
  navigation,
  showToast,
  authToken,
}) => {
  if (appleLoginInFlight) {
    return;
  }

  // Load the native module lazily so Android builds never touch it.
  const {appleAuth} = require('@invertase/react-native-apple-authentication');
  if (Platform.OS !== 'ios' || !appleAuth.isSupported) {
    showToast?.('Sign in with Apple is not available on this device');
    return;
  }

  appleLoginInFlight = true;
  try {
    const credential = await appleAuth.performRequest({
      requestedOperation: appleAuth.Operation.LOGIN,
      requestedScopes: [appleAuth.Scope.FULL_NAME, appleAuth.Scope.EMAIL],
    });

    if (!credential?.identityToken) {
      showToast?.('Apple did not return an identity token');
      return;
    }

    const cached = await readCachedProfile();
    const firstName =
      credential?.fullName?.givenName || cached?.firstName || '';
    const lastName =
      credential?.fullName?.familyName || cached?.lastName || '';
    const email = credential?.email || cached?.email || '';
    await cacheProfile({firstName, lastName, email});

    // The backend takes identity only from the signed token; the name is a hint
    // for the registration form because Apple leaves it out of the token.
    const payload = {
      provider: 'apple',
      access_token: credential.identityToken,
      first_name: firstName,
      last_name: lastName,
    };

    const response = await organizerRegisterSocialAPI({
      data: payload,
      authToken,
    });

    if (response?.response?.access_token) {
      dispatch(
        setLoginToken({
          loginToken: response.response.access_token,
          isLogin: true,
        }),
      );
      return;
    }

    if (response?.status === false) {
      showToast?.(backendErrorMessage(response));
      return;
    }

    const socialUser = response?.response || {};
    const name = [socialUser.first_name || firstName, socialUser.last_name || lastName]
      .filter(Boolean)
      .join(' ');
    navigation.navigate('CreateAccount', {
      email_id: socialUser.email_id || email,
      userData: {
        id: socialUser.social_id,
        name,
        email: socialUser.email_id || email,
        givenName: socialUser.first_name || firstName,
        familyName: socialUser.last_name || lastName,
      },
      IsGoogleLogin: false,
      social_id: socialUser.social_id,
      // Apple's token expires in 10 minutes; the backend's registration ticket lasts an hour.
      social_access_token: socialUser.social_access_token || credential.identityToken,
      provider: 'apple',
    });
  } catch (error) {
    const code = String(error?.code || '');
    // 1001 / ERR_REQUEST_CANCELED: the user closed the Apple sheet.
    if (!code.includes('CANCELED') && !code.includes('1001')) {
      showToast?.('Apple sign-in failed. Please try again.');
    }
  } finally {
    appleLoginInFlight = false;
  }
};
