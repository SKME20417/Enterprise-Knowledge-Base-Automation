variable "project" {
  description = "Project slug, used in resource names and the Project tag."
  type        = string
  default     = "ekba"
}

variable "environment" {
  description = "Deployment environment."
  type        = string

  validation {
    condition     = contains(["dev", "prod"], var.environment)
    error_message = "environment must be dev or prod."
  }
}

variable "callback_urls" {
  description = "Exact OAuth redirect URLs. Wildcards are not permitted by Cognito, and would be an open-redirect risk if they were."
  type        = list(string)
}

variable "logout_urls" {
  description = "Exact post-logout redirect URLs."
  type        = list(string)
}

variable "tags" {
  description = "Tags applied to taggable resources. Must include Project=ekba, which is the safety boundary for every destructive operation."
  type        = map(string)
}

variable "aws_region" {
  description = "Region hosting the user pool; forms part of the issuer URL."
  type        = string
}
