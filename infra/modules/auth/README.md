# Cognito auth module

Provisions the user pool, PKCE app client, hosted-UI domain, and role groups.

**Status: written, never applied.** Phase 14 provisions it with the rest of the
infrastructure. Nothing here has created an AWS resource.

## Decisions worth knowing

- **No client secret.** The SPA uses Authorization Code + PKCE. A secret shipped
  in browser JavaScript is not a secret, and having one invites the implicit
  flow, which puts tokens in the URL.
- **`prevent_destroy = true`** on the user pool. It holds real identities;
  losing it means every user is locked out with no recovery.
- **`prevent_user_existence_errors = ENABLED`.** Login failures do not reveal
  whether an account exists.
- **Admin-create only.** There is no self-service signup; tenants are
  provisioned by an operator.
- **Groups provision roles; the database enforces them.** `cognito:groups` maps
  to a role, but `users.role` is authoritative and drift is logged — a token
  issued before a demotion still carries the old group.

## Wiring the outputs

```
COGNITO_USER_POOL_ID = <user_pool_id>
COGNITO_CLIENT_ID    = <client_id>
COGNITO_REGION       = <aws_region>
```

The application derives the issuer and JWKS URI from these and compares `iss`
exactly.
