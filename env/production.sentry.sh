# Description: Sentry build-time and deploy-time credentials and project slugs for production.
#
# Sourced by env/production.frontend.sh (Vite sourcemaps) and the infra/dokku deploy recipe
# (release/deploy tracking), never pushed to runtime containers.

export OP_VAULT_UID="${OP_VAULT_UID:-qjgvx3wzvo3vz3vic7nhytqttm}"

op_inject_source <<'EOF'
# created a new organization token at: /settings/auth-tokens/
export SENTRY_AUTH_TOKEN="op://${OP_VAULT_UID}/4dsjcmjzybuipafki2wl2eovsy/authorization-token"
# slug is located at: /settings/organization/
export SENTRY_ORG="op://${OP_VAULT_UID}/4dsjcmjzybuipafki2wl2eovsy/organization-slug"
export SENTRY_FRONTEND_PROJECT="op://${OP_VAULT_UID}/4dsjcmjzybuipafki2wl2eovsy/frontend-project"
EOF

# export SENTRY_BACKEND_PROJECT when the API project slug differs from SENTRY_FRONTEND_PROJECT
# do not name it SENTRY_PROJECT; `sentry-cli releases finalize` would scope the release to one project
