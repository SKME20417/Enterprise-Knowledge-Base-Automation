output "user_pool_id" {
  description = "Cognito user pool ID (COGNITO_USER_POOL_ID)."
  value       = aws_cognito_user_pool.this.id
}

output "client_id" {
  description = "SPA app client ID (COGNITO_CLIENT_ID). Public by design — a PKCE client has no secret."
  value       = aws_cognito_user_pool_client.spa.id
}

output "issuer" {
  description = "Expected `iss` claim. The application compares this exactly."
  value       = "https://cognito-idp.${var.aws_region}.amazonaws.com/${aws_cognito_user_pool.this.id}"
}

output "jwks_uri" {
  description = "JWKS endpoint the token verifier fetches signing keys from."
  value       = "https://cognito-idp.${var.aws_region}.amazonaws.com/${aws_cognito_user_pool.this.id}/.well-known/jwks.json"
}

output "hosted_ui_domain" {
  description = "Cognito hosted UI domain prefix."
  value       = aws_cognito_user_pool_domain.this.domain
}
