##########################
# Dev Container Management
##########################

[script]
[arg("fast", long, help="skip waiting for healthy containers, useful for CI runs", flag)]
[arg("latest", long, help="pull latest images and recreate services", flag)]
[arg("dev", long, help="include dev-profile containers such as chrome-dev", flag)]
docker_up fast latest dev: _not_production
	# if images have already been pulled, this ensures the latest versions are pulled so they match with
	# CI or other environments that are pulling fresh versions of the images
	if {{ latest || "false" }}; then
		docker compose {{ if dev { "--profile dev" } }} pull
	fi

	# force a restart to pick up the latest pulled images
	if {{ latest || "false" }}; then
		docker compose {{ if dev { "--profile dev" } }} up -d --force-recreate {{ if !fast { "--wait" } }}
	else
		docker compose {{ if dev { "--profile dev" } }} up -d {{ if !fast { "--wait" } }}
	fi

	# using host names enables us to (a) avoid exposing ports to the host machine and (b) have dns names for each service
	# this is done for us on macOS via OrbStack.
	#
	# on CI and native Linux we map service names into /etc/hosts via docker-hosts
	# this works well on Linux, but not on WSL — default WSL config does not assign each container a unique address.
	just _docker_hosts_sync

	if {{ latest || "false" }}; then
		just db_migrate
		just py_cli write-versions
		git add .service-versions
	fi

# Map running container hostnames into /etc/hosts on Linux (CI and local).
# mise which returns a real binary; a shim breaks under sudo because HOME=/root
_docker_hosts_sync:
	if [[ "$(uname -s)" == "Linux" ]]; then \
		sudo "$(mise which docker-hosts)"; \
	fi

# stop all containers and remove the images
docker_down: db_down
	docker compose --profile '*' down

# open redis database in the default macos GUI
redis_open: _dev_only
	open "$REDIS_URL" -a TablePlus
