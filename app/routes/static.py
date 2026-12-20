"""
The react-router application is setup as a SPA. This logic configures the fast API server to serve the static SPA assets.

There are some nuances we need to consider:

* The generated SPA API client use a specific host for access. This changes depending
  on the environment. This means, in order to run integration tests on the application
  we need to build the assets in an environment distinct from production, with the right
  target host configured.

* In development, we don't want to statically serve the assets. We want to use live reloaded react for a fast dev loop.
  The logic here is only used in production and integration tests, which reduces the test coverage and makes this logic
  more risky.

* At-scale, it makes sense to host assets on a CDN. However, serving assets out of a single container simplifies the
  deployment process and should be performant enough for most applications.


"""

import mimetypes
import re
from pathlib import Path
from typing import ClassVar, override

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from starlette.datastructures import Headers
from starlette.types import Scope

from app import log, root
from app.constants import JAVASCRIPT_CLIENT_BUILD_DIR
from app.environments import (
    is_development,
    is_local_testing,
)
from app.utils.patching import hash_function_code

# make sure the underlying implementation here does not change significantly, since we are using undocumented APIs
# https://github.com/encode/starlette/commit/bc3b4002e241353d96e1ad18d8c6b5fc4f8463df
assert (
    hash_function_code(StaticFiles.lookup_path)
    == "29a7e5ee3f4087225b05844abae0325934385da07185d10d9c86d960c41afbe9"
)

HTML_NOCACHE_HEADERS = {
    # allow storage but require revalidation to avoid stale SPA shell
    "Cache-Control": "no-cache, max-age=0, must-revalidate",
    "Pragma": "no-cache",
    "Expires": "0",
    "Accept-Ranges": "none",
}
"""
Without these headers, the index.html response will be cached and therefore can easily serve stale content.
This did not cause issues on Chrome, but Safari heavily caches files without these directives. This seems to only
happen with static HTML (since all of the other assets are hashed based on their content).

For this reason, anytime we are serving static HTML, we should never cache the file. Instead, the client should pull it
on every page load since it (a) is very small and (b) mostly links out to other files (JS, CSS, etc), which we can safely cache.

https://claude.ai/share/882b6f3f-9212-41ae-9594-1c32f03b8825
"""

GZIP_HEADERS = {
    "Content-Encoding": "gzip",
    "Vary": "Accept-Encoding",
    # we don't support streaming, but if we don't explicitly say we can't do streaming (range request)
    # nginx will advertise and some bots/fancy browsers will attempt to do range requests causing
    # a flood of exceptions in our application. This never occurs right away, but as the files age
    # (if there's no recent deploys) clients will attempt to do range requests and you'll see a bunch of errors
    "Accept-Ranges": "none",
}
"""
It's critical to `copy()` these headers. If they aren't copied for each request, it's possible for FastAPI or Starlette
to mutate them in a way that causes future requests to fail. This occurred for us specifically around content ranges.
"""

# TODO remove the file extension from the pattern once we are comfortable with this logic
VITE_HASH_PATTERN = re.compile(r".+-[A-Za-z0-9_-]{8}\.(?:js|css|png|webp)(?:\.gz)?$")


class GZipStaticFiles(StaticFiles):
    """
    - Meant to be used when mounting a static asset directory
    - Check for a precompressed gz file and serve that instead. Loosely based on GZipMiddleware
    - Detects a content-based hash in the file path and adds the CDN headers to the response for reverse proxy caching
    """

    CDN_HEADERS: ClassVar[dict[str, str]] = {
        # these are carefully defined headers for asset caching when using a CDN / reverse proxy. This allows cloudflare
        # to cache assets with a content-based hash without hitting the origin server.
        #
        # - public: the asset is public and can be cached by a CDN / reverse proxy
        # - max-age: 1 year
        # - immutable: the asset is immutable and will not change
        "Cache-Control": "public, max-age=31536000, immutable",
    }

    # TODO for hashed asset files, we should add a very long cache header: public, max-age=31536000, immutable
    # TODO should we assert against the three possible types we would expecvt here?

    @override
    async def get_response(self, path: str, scope: Scope):
        # GZipMiddleware checks the scope for HTTP
        if scope["type"] == "http":
            headers = Headers(scope=scope)

            # browser must indicate that it supports gzip
            if "gzip" in headers.get("Accept-Encoding", ""):
                # returns tuple where first element is a string full path on the local filesystem
                # and second is stat information
                full_path = Path(self.lookup_path(path)[0])
                gz_path = full_path.parent / f"{full_path.name}.gz"

                # not all assets have a gzip version
                if gz_path.exists():
                    content_type, _ = mimetypes.guess_type(full_path)
                    headers = GZIP_HEADERS.copy()

                    if self.has_vite_hash(str(full_path)):
                        headers.update(self.CDN_HEADERS.copy())

                    return FileResponse(
                        gz_path,
                        # FileResponse uses `guess_type` but falls back to `text/plain`, we mimic this behavior, but
                        # for the non-gzipped file
                        media_type=(content_type or "text/plain"),
                        headers=headers,
                    )

        response = await super().get_response(path, scope)

        if self.has_vite_hash(path):
            response.headers.update(self.CDN_HEADERS.copy())

        return response

    def has_vite_hash(self, path: str) -> bool:
        """
        Vite includes a content-based hash in the file name. This is used to bust the cache when the file content changes.

        We detect this 8 character hash in the file name"
        """

        filename = Path(path).name
        return bool(VITE_HASH_PATTERN.match(filename))


def mount_public_directory(app: FastAPI):
    public_path = root / JAVASCRIPT_CLIENT_BUILD_DIR

    # in development, a separate py & js server will be used, if the development build DNE that's fine
    if not public_path.exists() and (is_development() or is_local_testing()):
        log.warning(
            "The development build does not exist. Static files will not be served",
            build_path=public_path,
        )
        return app

    # it's possible for the public directory to exist, but the assets to not be built (if we've recently cleaned up all tmp directories)
    # by testing if this exists, we also test to ensure the general public folder exists
    public_asset_directory = public_path / "assets"

    if not public_asset_directory.exists():
        raise RuntimeError(
            f"Client assets do not exist '{public_asset_directory}'. Please run `just py_js-build`"
        )

    app.mount(
        "/assets",
        GZipStaticFiles(
            directory=public_asset_directory,
            # serve index.html for all folders in the public directory
            html=False,
        ),
        name="public",
    )

    @app.get("/", include_in_schema=False)
    async def javascript_index():
        # recreating the same FileResponse object each time is intentional
        # without this, we run the risk of some strange state issue corrupting the request
        # and causing issues over time.
        return FileResponse(
            public_path / "index.html",
            headers=HTML_NOCACHE_HEADERS.copy(),
        )

    build_root = public_path.resolve()

    @app.get("/{path:path}", include_in_schema=False)
    async def frontend_handler(path: str):
        """
        This is a very dangerous piece of code: if this is not last it will override other routes in the application

        Without this, non-index RR routes will not work. When a path is requested that does not exist in the fastapi
        application, it servers up the index.html file. Most likely, this path is a RR route.

        https://gist.github.com/ultrafunkamsterdam/b1655b3f04893447c3802453e05ecb5e
        """
        fp = (public_path / path).resolve()

        # Raw requests can contain `..` segments. Keep file reads inside the build directory.
        if not fp.is_relative_to(build_root):
            return FileResponse(
                public_path / "index.html",
                headers=HTML_NOCACHE_HEADERS.copy(),
            )

        # react-router puts prerendered HTML routes into the `index.html` in directory name of the route requested
        # https://reactrouter.com/how-to/pre-rendering
        prerender_path = fp / "index.html"
        if prerender_path.is_file():
            return FileResponse(prerender_path, headers=HTML_NOCACHE_HEADERS.copy())

        # non-existent paths and existing directories without index.html (e.g. /.well-known/, /images/) fall back to the SPA shell
        if not fp.is_file():
            return FileResponse(
                public_path / "index.html",
                headers=HTML_NOCACHE_HEADERS.copy(),
            )

        # if an abs path to to a public/ file (like robots.txt) is specified by the request, that file will be served directly

        # if you prerender `/` a .html file an additional HTML file is generated which is used to load the front page
        # it's also possible that additional HTML files are used or generated which should also not be cached
        headers = HTML_NOCACHE_HEADERS.copy() if str(fp).endswith(".html") else None

        return FileResponse(fp, headers=headers)

    return app
