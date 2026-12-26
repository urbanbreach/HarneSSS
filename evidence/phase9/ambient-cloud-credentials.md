# Ambient cloud credentials

`core/provider/ambient.blood` exposes typed, secret-preserving resolvers used by cloud adapters:

- `resolve_bedrock_credentials()` precedence:
  1. `AWS_BEARER_TOKEN_BEDROCK`
  2. `AWS_WEB_IDENTITY_TOKEN_FILE` + `AWS_ROLE_ARN` (validated optional session name)
  3. `AWS_CONTAINER_CREDENTIALS_RELATIVE_URI` or `AWS_CONTAINER_CREDENTIALS_FULL_URI` with `AWS_CONTAINER_AUTHORIZATION_TOKEN` or token file
  4. `AWS_ACCESS_KEY_ID` + `AWS_SECRET_ACCESS_KEY` (+ `AWS_SESSION_TOKEN`)
  5. `AWS_PROFILE` / `AWS_DEFAULT_PROFILE` shared credentials file, then shared config profile
- `resolve_google_credentials()` precedence:
  1. `GOOGLE_API_KEY` / `GEMINI_API_KEY`
  2. `GOOGLE_APPLICATION_CREDENTIALS`
  3. gcloud ADC file (service account, authorized user, external account)
  4. GCE metadata host only when `GCE_METADATA_HOST` or `GCE_METADATA_IP` is configured

All files use bounded no-follow reads, values are single-line without NUL/CR/LF, malformed or partial credential inputs fail closed, and diagnostics expose only non-secret source labels. `core/provider/ambient_tests.blood` covers precedence, profile sections, service-account/authorized-user/external-account ADC parsing, metadata opt-in, and fail-closed cases; `blood test core/provider/ambient_tests.blood` passes 2/2.
