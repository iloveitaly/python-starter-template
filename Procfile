# Whether or not you use a Procfile in production, it's a great a way to canonically define your process types.
# Since this is effectively a simple yaml file, you can extract process types using yq or other tooling rather than
# scattering and duplicating process definitions throughout your codebase.

# dokku and other systems like `web` instead of something more specific, like api
web: python main.py
# by default, DBOS executes jobs inside `web`. To run a dedicated worker instead, uncomment below, set DISABLED_EMBEDDED_WORKER=true on `web`, and add `worker` to `formation` in infra/dokku/app.json
# worker: python worker.py
console: bash -l
