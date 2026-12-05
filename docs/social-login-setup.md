# Google and Apple sign-in: going live

All the code is in place. Each app hides its Google button until real client IDs
replace the `REPLACE_WITH_…` placeholders. Apple sign-in works once the backend
has `APPLE_CLIENT_IDS` and each bundle ID has the capability turned on.

## How it works

1. The app gets a signed ID token from Google or Apple and sends it to
   `register_social` (`/customer_app/users/register_social` or
   `/organizer_app/login/register_social`).
2. The backend checks the signature, issuer, expiry and audience, and takes the
   social ID and email **only** from the token
   (`Backend/app/services/customer/social.py`).
3. If the identity is linked to an account, or its email is **verified** by the
   provider and matches an existing account of that role, the user is signed in.
4. Otherwise the response has `is_register: false` plus a `social_access_token`.
   That is a one-hour **registration ticket** signed by the backend, because
   Apple tokens expire after 10 minutes, which is shorter than the sign-up
   form. The apps send the ticket back as the social token at registration.

## 1. Google Cloud: use ONE project

Google sign-in fails on Android with `DEVELOPER_ERROR` (code 10) unless the Web
client and the Android clients are in the **same** project. Right now they are
not:

| Where | Project number |
|---|---|
| `OnDeenUser/android/app/google-services.json` (Firebase `ondeen-c15f4`) | `1015708537755` |
| Swift app `GoogleService-Info.plist` (iOS client for `com.ondeen.user`) | `1015708537755` |
| Debug Android OAuth clients in `google-oauth/` | `442569324514` |
| `OnDeenOrganiser/android/app/google-services.json` | `514484085379` |

`ondeen-c15f4` (`1015708537755`) already has a Web client, an iOS client and an
Android client for the User app, so it is the natural choice. In that project
(**APIs & Services → Credentials**), create or confirm:

| Client type | For | Notes |
|---|---|---|
| Web application | all apps | The apps request ID tokens for this client. |
| Android | `com.ondeen.user` | Add the debug, upload **and** Play App Signing SHA-1s. |
| Android | `com.ondeenorganiser` | Same. |
| iOS | `com.ondeen.user` | Already exists: `1015708537755-71fr…`. |
| iOS | `com.app.ondeenorganizer` | New. |

After adding SHA-1s, download fresh `google-services.json` files for both
Android apps.

## 2. Apple Developer

- **Identifiers →** `com.ondeen.user` and `com.app.ondeenorganizer` →
  turn on **Sign in with Apple**, then regenerate the provisioning profiles.
- The User and Swift apps already have the entitlement. This change adds
  `OnDeenOrganiser/ios/OnDeenOrganiser/OnDeenOrganiser.entitlements`.

## 3. Fill in the placeholders

| File | Value |
|---|---|
| `Backend` env (Railway) `GOOGLE_OAUTH_CLIENT_IDS` | Web client ID, plus the Swift app's iOS client ID if its `OnDeenGoogleServerClientID` stays unset |
| `Backend` env (Railway) `APPLE_CLIENT_IDS` | `com.ondeen.user,com.app.ondeenorganizer` |
| `OnDeenUser/src/helpers/socialAuthConfig.js` | `GOOGLE_WEB_CLIENT_ID`, `GOOGLE_IOS_CLIENT_ID` (User iOS client) |
| `OnDeenUser/ios/OnDeen/Info.plist` | `com.googleusercontent.apps.REPLACE_WITH_IOS_CLIENT_ID` → reversed User iOS client ID |
| `OnDeenOrganiser/src/helpers/socialAuthConfig.js` | `GOOGLE_WEB_CLIENT_ID`, `GOOGLE_IOS_CLIENT_ID` (Organiser iOS client) |
| `OnDeenOrganiser/ios/OnDeenOrganiser/Info.plist` | reversed Organiser iOS client ID |
| `OnDeenUserSwiftApp/OnDeen/Info.plist` `OnDeenGoogleServerClientID` | Web client ID (optional; without it the token audience is the iOS client) |

The reversed client ID for `123-abc.apps.googleusercontent.com` is
`com.googleusercontent.apps.123-abc`.

## 4. Build steps

- Organiser iOS: run `cd OnDeenOrganiser/ios && pod install` (this change adds
  `@invertase/react-native-apple-authentication`).
- Rebuild both Android apps with the new `google-services.json`.

## 5. Test on real devices

- [ ] Android User app: Google, new account → registration → signed in
- [ ] Android User app: Google, existing email account → signed straight in
- [ ] iOS User app: Apple, "Hide my email" → registration asks for an email
- [ ] iOS User app: Google
- [ ] Organiser app (both platforms): Google; Organiser iOS: Apple
- [ ] Swift app: Google and Apple
- [ ] Wait more than 10 minutes on the Apple registration form, then submit: it still succeeds

The Swift app's `RegisterController.triggerRegisterUser` only prints the payload in
`DEBUG` builds (`#if DEBUG … #else` register), so test registration there with a
Release build.
