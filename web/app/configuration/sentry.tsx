import {
  environmentName,
  isDevelopment,
  isProduction,
  isTesting,
  requireEnv,
} from "~/utils/environment"

import * as Sentry from "@sentry/react"
import * as SentryReactRouter from "@sentry/react-router"

// sentry browser replay and feedback integrations require browser globals because root.tsx runs in node during prerender
if (typeof window !== "undefined" && isProduction()) {
  Sentry.init({
    dsn: requireEnv("VITE_SENTRY_DSN"),

    // Adds request headers and IP for users, for more info visit:
    // https://docs.sentry.io/platforms/javascript/guides/react-router/configuration/options/#datacollection
    dataCollection: {
      userInfo: true,
      cookies: true,
      httpHeaders: true,
      urlQueryParams: true,
    },

    environment: environmentName(),
    // release is injected into index.html via <meta name="sentry-release"> by the sentryReactRouter Vite plugin

    integrations: [
      // TODO move init to a client-only module. root.tsx imports this file while
      // prerendering, and the node entry does not export reactRouterTracingIntegration
      typeof SentryReactRouter.reactRouterTracingIntegration === "function"
        ? SentryReactRouter.reactRouterTracingIntegration()
        : Sentry.browserTracingIntegration(),
      // Replay is only available in the client
      Sentry.replayIntegration(),
      Sentry.feedbackIntegration({
        colorScheme: "system",
        showBranding: false,
        autoInject: false,
      }),
    ],

    // assume `contains` on all string entries
    denyUrls: ["youtube.com"],

    ignoreErrors: [
      // js.stripe.com fetch fails in-browser (adblock, offline, in-app browsers like Instagram)
      /Failed to load Stripe\.js/,
      // WebKit: module script couldn't be fetched/evaluated (network, blocker, CDN, MIME/CORS)
      /Importing a module script failed/,
    ],

    // 1.0 to capture 100% of transactions for performance monitoring.
    tracesSampleRate: 0.05,

    // TODO(mbianco) pull domain from ENV
    // TODO(mbianco) should pull localias as well
    // Set `tracePropagationTargets` to control for which URLs distributed tracing should be enabled
    // tracePropagationTargets: ["localhost", /^https:\/\/yourserver\.io\/api/],

    // Capture Replay for 5% of all sessions,
    // plus for 100% of sessions with an error
    replaysSessionSampleRate: 0.05,
    replaysOnErrorSampleRate: 1.0,
  })
}

export default function withSentryProvider<Props extends object>(
  Component: React.ComponentType<Props>,
) {
  // if this is enabled in testing, it impacts the resulting debugging output provided
  // https://discord.com/channels/621778831602221064/1307425055667519578
  // TODO should add env var for testing the sentry error reporting experience
  if (isDevelopment() || isTesting()) {
    return (props: Props) => <Component {...props} />
  }

  return (props: Props) => (
    <Sentry.ErrorBoundary
      // TODO implement custom fallback for a nicer experience
      showDialog
    >
      <Component {...props} />
    </Sentry.ErrorBoundary>
  )
}
