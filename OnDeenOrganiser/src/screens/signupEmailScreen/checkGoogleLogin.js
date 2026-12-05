import {organizerRegisterSocialAPI} from '../../services/authService';
import {setLoginToken} from '../../redux/slices/loginSlice';
import {Platform} from 'react-native';
import {getGoogleSignInConfig} from '../../helpers/socialAuthConfig';

const googleErrorMessage = error => {
  const code = error?.code || '';

  if (code === 'SIGN_IN_CANCELLED') {
    return 'Google sign-in was cancelled';
  }
  if (code === 'IN_PROGRESS') {
    return 'Google sign-in is already in progress';
  }
  if (code === 'PLAY_SERVICES_NOT_AVAILABLE') {
    return 'Google Play Services is not available';
  }
  if (code === 'NOT_CONFIGURED') {
    return 'Google sign-in is not configured on this build';
  }
  if (isDeveloperConfigurationError(error)) {
    return 'Google sign-in is misconfigured for this build. Please use another option.';
  }

  return 'Google sign-in failed. Please try again.';
};

const backendErrorMessage = response => {
  const message = response?.response?.message || '';
  if (message.includes('Repository error') || message.includes('psycopg2')) {
    return 'Google login failed. Please try again.';
  }
  return message || 'Google login failed';
};

// DEVELOPER_ERROR (code 10) means the OAuth clients don't match this build:
// wrong SHA-1, or web and Android clients from different Google Cloud projects.
function isDeveloperConfigurationError(error) {
  const code = String(error?.code || '');
  const message = String(error?.message || '');
  return (
    code === '10' ||
    code.includes('DEVELOPER_ERROR') ||
    message.includes('DEVELOPER_ERROR') ||
    message.includes('ApiException: 10')
  );
}

let googleLoginInFlight = false;

const signInWithGoogle = async GoogleSignin => {
  const googleConfig = getGoogleSignInConfig();
  if (!googleConfig) {
    const error = new Error('Google sign-in is not configured for this build');
    error.code = 'NOT_CONFIGURED';
    throw error;
  }
  GoogleSignin.configure(googleConfig);
  return GoogleSignin.signIn();
};

export const handleGoogleLogin = async ({
  dispatch,
  navigation,
  GoogleSignin,
  showToast,
  authToken,
}) => {
  if (googleLoginInFlight) {
    return;
  }

  googleLoginInFlight = true;
  try {
    // Play Services only exist on Android.
    if (Platform.OS === 'android') {
      const hasPlayServices = await GoogleSignin.hasPlayServices({
        showPlayServicesUpdateDialog: true,
      });

      if (!hasPlayServices) {
        showToast?.('Google Play Services is not available');
        return;
      }
    }

    const userInfo = await signInWithGoogle(GoogleSignin);
    // v13 reports a cancelled sign-in as a result, not an error.
    if (userInfo?.type === 'cancelled') {
      return;
    }
    const googleUser = userInfo?.data?.user || userInfo?.user;

    if (!googleUser?.email || !googleUser?.id) {
      showToast?.('Google did not return a usable organizer account');
      return;
    }

    const tokens = await GoogleSignin.getTokens().catch(() => ({}));
    // The backend only trusts a Google ID token.
    const idToken =
      tokens?.idToken || userInfo?.data?.idToken || userInfo?.idToken;
    if (!idToken) {
      showToast?.('Failed to get authentication token from Google');
      return;
    }
    const payload = {
      provider: 'google',
      access_token: idToken,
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

    const socialUser = response?.response || payload;
    navigation.navigate('CreateAccount', {
      email_id: socialUser.email_id || googleUser.email,
      userData: googleUser,
      IsGoogleLogin: true,
      social_id: socialUser.social_id || googleUser.id,
      // The backend's registration ticket outlives the Google token.
      social_access_token: socialUser.social_access_token || payload.access_token,
      provider: 'google',
    });
  } catch (error) {
    showToast?.(googleErrorMessage(error));
  } finally {
    googleLoginInFlight = false;
  }
};
