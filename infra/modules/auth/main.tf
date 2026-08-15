##############################################################################
# Cognito user pool, app client, and role groups.
#
# NOT APPLIED YET. Written in Phase 3 so the auth contract is version-
# controlled alongside the code that verifies it; provisioning happens in
# Phase 14 with the rest of the infrastructure.
#
# The user pool holds real user identities, so it is treated as stateful:
# `prevent_destroy` is on, and deletion protection is enabled in production.
##############################################################################

terraform {
  required_version = ">= 1.9"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.70"
    }
  }
}

resource "aws_cognito_user_pool" "this" {
  name = "${var.project}-${var.environment}-users"

  # Email is the login identifier; usernames are not separately mutable.
  username_attributes      = ["email"]
  auto_verified_attributes = ["email"]

  password_policy {
    minimum_length                   = 12
    require_lowercase                = true
    require_uppercase                = true
    require_numbers                  = true
    require_symbols                  = true
    temporary_password_validity_days = 3
  }

  # MFA is optional in dev to keep local onboarding cheap, and required in
  # production because these credentials reach confidential documents.
  mfa_configuration = var.environment == "prod" ? "ON" : "OPTIONAL"

  software_token_mfa_configuration {
    enabled = true
  }

  account_recovery_setting {
    recovery_mechanism {
      name     = "verified_email"
      priority = 1
    }
  }

  admin_create_user_config {
    # Tenants are provisioned by an operator; there is no self-service signup.
    allow_admin_create_user_only = true
  }

  user_pool_add_ons {
    advanced_security_mode = var.environment == "prod" ? "ENFORCED" : "AUDIT"
  }

  deletion_protection = var.environment == "prod" ? "ACTIVE" : "INACTIVE"

  lifecycle {
    prevent_destroy = true
  }

  tags = var.tags
}

##############################################################################
# App client.
#
# No client secret: this is a public SPA client using Authorization Code with
# PKCE. A secret embedded in browser JavaScript is not a secret, and having
# one would tempt someone into the implicit flow instead.
##############################################################################
resource "aws_cognito_user_pool_client" "spa" {
  name         = "${var.project}-${var.environment}-spa"
  user_pool_id = aws_cognito_user_pool.this.id

  generate_secret = false

  allowed_oauth_flows_user_pool_client = true
  allowed_oauth_flows                  = ["code"] # never "implicit"
  allowed_oauth_scopes                 = ["openid", "email", "profile"]
  supported_identity_providers         = ["COGNITO"]

  callback_urls = var.callback_urls
  logout_urls   = var.logout_urls

  # Short access tokens limit the window in which a revoked permission is
  # still honoured; rotation means a stolen refresh token is single-use.
  access_token_validity  = 60 # minutes
  id_token_validity      = 60 # minutes
  refresh_token_validity = 7  # days

  token_validity_units {
    access_token  = "minutes"
    id_token      = "minutes"
    refresh_token = "days"
  }

  enable_token_revocation       = true
  prevent_user_existence_errors = "ENABLED" # do not confirm which accounts exist

  explicit_auth_flows = [
    "ALLOW_REFRESH_TOKEN_AUTH",
    "ALLOW_USER_SRP_AUTH",
  ]

  read_attributes  = ["email", "email_verified", "name"]
  write_attributes = ["email", "name"]
}

resource "aws_cognito_user_pool_domain" "this" {
  domain       = "${var.project}-${var.environment}"
  user_pool_id = aws_cognito_user_pool.this.id
}

##############################################################################
# Role groups.
#
# Group membership is how a role is *provisioned*. The application treats the
# `users` table as authoritative and logs any drift — a token issued before a
# demotion still carries the old group.
##############################################################################
resource "aws_cognito_user_group" "roles" {
  for_each = {
    "ekba-user"       = { precedence = 30, description = "Query and upload within granted departments" }
    "ekba-dept-admin" = { precedence = 20, description = "Manage documents and grants for owned departments" }
    "ekba-admin"      = { precedence = 10, description = "Tenant-wide administration and metrics" }
  }

  name         = each.key
  user_pool_id = aws_cognito_user_pool.this.id
  description  = each.value.description
  precedence   = each.value.precedence
}
