import {Platform} from 'react-native';

// Google sign-in client IDs. Replace both placeholders with clients from the
// SAME Google Cloud project as the Android OAuth clients (see docs/social-login-setup.md):
//  - WEB: the "Web application" client. ID tokens are issued for it, and the
//    backend's GOOGLE_OAUTH_CLIENT_IDS must list it.
//  - IOS: the "iOS" client for bundle ID com.app.ondeenorganizer. Its reversed form
//    must also replace the placeholder URL scheme in ios/OnDeenOrganiser/Info.plist.
// Until both are real values, the Google button stays hidden on that platform.
export const GOOGLE_WEB_CLIENT_ID = 'REPLACE_WITH_WEB_CLIENT_ID.apps.googleusercontent.com';
export const GOOGLE_IOS_CLIENT_ID = 'REPLACE_WITH_IOS_CLIENT_ID.apps.googleusercontent.com';

export const isRealGoogleClientId = value =>
  typeof value === 'string' &&
  value.endsWith('.apps.googleusercontent.com') &&
  !value.startsWith('REPLACE_WITH');

// Returns the GoogleSignin.configure() options, or null when this build has no real IDs.
export const getGoogleSignInConfig = (platform = Platform.OS) => {
  if (!isRealGoogleClientId(GOOGLE_WEB_CLIENT_ID)) {
    return null;
  }
  if (platform === 'ios') {
    if (!isRealGoogleClientId(GOOGLE_IOS_CLIENT_ID)) {
      return null;
    }
    return {webClientId: GOOGLE_WEB_CLIENT_ID, iosClientId: GOOGLE_IOS_CLIENT_ID, offlineAccess: false};
  }
  return {webClientId: GOOGLE_WEB_CLIENT_ID, offlineAccess: false};
};

export const isGoogleSignInConfigured = (platform = Platform.OS) =>
  getGoogleSignInConfig(platform) !== null;
