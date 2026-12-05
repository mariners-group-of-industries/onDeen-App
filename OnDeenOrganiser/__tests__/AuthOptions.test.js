const fs = require('fs');
const path = require('path');

const read = relativePath =>
  fs.readFileSync(path.join(__dirname, '..', relativePath), 'utf8');

describe('organiser authentication options', () => {
  it('starts with one mobile login/signup surface and exposes the password return path', () => {
    const navigator = read('src/navigation/AuthNavigator.tsx');
    const signup = read('src/screens/signupScreen/index.tsx');
    const login = read('src/screens/loginScreen/index.tsx');

    expect(navigator).toContain('initialRouteName="Signup"');
    expect(navigator).toContain('name="Signup"');
    expect(signup).toContain('Log in or sign up to get started.');
    expect(login).toContain('Return to other sign-in options');
    expect(login).not.toContain('<SocialLogin');
  });

  it('does not invoke native Google configuration when the organiser build has no client id', () => {
    const google = read('src/screens/signupEmailScreen/checkGoogleLogin.js');
    const constant = read('src/helpers/Constant.tsx');

    expect(constant).not.toContain('GOOGLESIGNINWEBCLIENTID');
    expect(google).toContain("code = 'NOT_CONFIGURED'");
    expect(google).not.toContain('google2');
    expect(google).toContain('userInfo?.data?.idToken');
    expect(google).not.toContain('GoogleSignin.configure({});');
  });

  it('treats placeholder Google client IDs as not configured', () => {
    const config = require('../src/helpers/socialAuthConfig');
    expect(config.isRealGoogleClientId(config.GOOGLE_WEB_CLIENT_ID)).toBe(false);
    expect(config.getGoogleSignInConfig('android')).toBeNull();
    expect(config.getGoogleSignInConfig('ios')).toBeNull();
    expect(config.isRealGoogleClientId('123-abc.apps.googleusercontent.com')).toBe(true);
  });

  it('wires Sign in with Apple to the verified-token flow', () => {
    const social = read('src/common/SocialLogin.jsx');
    const emailSignup = read('src/screens/signupEmailScreen/index.jsx');
    const apple = read('src/screens/signupEmailScreen/checkAppleLogin.js');
    const entitlements = read('ios/OnDeenOrganiser/OnDeenOrganiser.entitlements');

    expect(social).toContain('onPress={handleApplePress}');
    expect(social).not.toContain('onPress={() => {}}');
    expect(emailSignup).toContain('handleAppleLogin(');
    expect(apple).toContain("provider: 'apple'");
    expect(apple).toContain('access_token: credential.identityToken');
    expect(apple).toContain('socialUser.social_access_token || credential.identityToken');
    expect(entitlements).toContain('com.apple.developer.applesignin');
  });

  it('keeps extra label-to-input spacing on the password login form', () => {
    const styles = read('src/screens/loginScreen/styles.tsx');
    expect(styles).toContain('inputTitle');
    expect(styles).toContain('marginBottom: heightScale(10)');
  });
});
