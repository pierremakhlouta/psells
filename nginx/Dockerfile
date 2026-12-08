# PSells' nginx: the pinned official nginx image with Alpine's security fixes
# for the packages it carries, before nginx has rebuilt it with them.
#
# In October 2026 the newest nginx images still carried pcre2 10.48 and zlib
# 1.3.2-r0, each with a high-severity flaw, and OpenSSL 3.5.8, so those were
# upgraded here; nginx 1.30.8 has those fixed. In December 2026 it still
# carried zlib 1.3.2-r1 (a critical flaw, CVE-2026-4738), OpenSSL 3.5.9-r1
# and busybox 1.37.0-r31 (high flaws, busybox's CVE-2026-140044 among them),
# when Alpine 3.24 already had zlib 1.4, OpenSSL 3.5.10 and busybox r32:
# zlib, libssl3 and libcrypto3, and busybox, busybox-binsh and ssl_client,
# the three packages built from it, are upgraded now. Building on the pinned image and
# upgrading those packages, and only those, keeps nginx itself exactly as
# published while the scan in image.yml passes without exceptions.
# --no-cache leaves no package index in the image. Remove a name once the
# pinned image has its fix.
#
# Nothing is copied in: nginx's configuration stays in this folder, mounted
# read-only by compose.yaml, as before. CI builds, scans and publishes this
# image beside the app's, as ghcr.io/pierremakhlouta/psells:nginx-<commit>.
# Dependabot watches the FROM line.
FROM nginx:1.30.8-alpine-slim@sha256:e9eaa7298465eab06d618c51556fdcf3fb5061f9ff40bd28ee898fbd7ee7f900

RUN apk upgrade --no-cache zlib libssl3 libcrypto3 busybox busybox-binsh ssl_client
