AI_CLIENTS := "antigravity,cursor,codex"
AI_BROWSER_CLIENTS := "codex"

# for additional ai configuration, see https://github.com/iloveitaly/dotfiles/blob/master/brew.sh#L88
ai_setup:
    pnpx skills@latest add https://github.com/iloveitaly/ai-skills -g --all

    mcp-add \
      --name chrome-devtools \
      --type stdio \
      --command "pnpx chrome-devtools-mcp@latest --browserUrl ${CHROME_DEV_CDP_URL}" \
      --scope project \
      --clients {{ AI_BROWSER_CLIENTS }}

    mcp-add \
      --name terraform \
      --type stdio \
      --command "docker run -i --rm hashicorp/terraform-mcp-server:latest" \
      --scope project \
      --clients {{ AI_CLIENTS }}

    mcp-add \
      --name posthog \
      --type http \
      --url "https://mcp.posthog.com/mcp" \
      --scope project \
      --clients {{ AI_CLIENTS }}

    mcp-add \
      --name sentry \
      --type http \
      --url "https://mcp.sentry.dev/mcp" \
      --scope project \
      --clients {{ AI_CLIENTS }}
