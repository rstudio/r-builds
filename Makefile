PLATFORMS := ubuntu-2004 ubuntu-2204 ubuntu-2404 ubuntu-2604 debian-13 centos-7 centos-8 manylinux_2_28 manylinux_2_34 musllinux_1_2 rhel-9 rhel-10 opensuse-156 opensuse-160 fedora-43 fedora-44 fedora-45

docker-build:
	@cd builder && docker compose build --parallel

docker-down:
	@cd builder && docker compose down

docker-build-r: docker-build
	@cd builder && docker compose up

docker-shell-r-env:
	@cd builder && docker compose run --entrypoint /bin/bash ubuntu-2004

unit-test:
	bash test/test-install-unit.sh
	python3 -m pytest test_get_matrix.py -v
	cd builder/portable-r && python3 -m pytest test_delocate_r.py test_generate_sbom.py -v

define GEN_TARGETS
# Use PLATFORM_ARCH to override the architecture, e.g. PLATFORM_ARCH=linux/arm64 or PLATFORM_ARCH=linux/amd64
# If unset, PLATFORM_ARCH will default to the architecture of the host machine.
docker-build-$(platform):
	@cd builder && PLATFORM_ARCH=$(PLATFORM_ARCH) docker compose build $(platform)

build-r-$(platform):
	cd builder && R_VERSION=$(R_VERSION) PLATFORM_ARCH=$(PLATFORM_ARCH) docker compose run --rm $(platform)

test-r-$(platform):
	@cd test && R_VERSION=$(R_VERSION) PLATFORM_ARCH=$(PLATFORM_ARCH) docker compose run --rm $(platform)

publish-r-$(platform):
	aws s3 cp builder/integration/tmp/r/$(platform)/ s3://$(S3_BUCKET)/r/$(platform) --recursive
	aws s3 cp builder/integration/tmp/$(platform)/ s3://$(S3_BUCKET)/r/$(platform)/pkgs --recursive

bash-$(platform):
	docker run -it --rm --entrypoint /bin/bash -v $(CURDIR):/r-builds r-builds:$(platform)

.PHONY: docker-build-$(platform) build-r-$(platform) test-r-$(platform) publish-r-$(platform) bash-$(platform)
endef

$(foreach platform,$(PLATFORMS), \
    $(eval $(GEN_TARGETS)) \
)

# Extra test services in test/docker-compose.yml that are not platforms, such
# as manylinux_2_34-rocky-9 (a portable build tested on another distro). CI
# doesn't run these. Explicit test-r-<platform> targets above take precedence.
test-r-%:
	@cd test && R_VERSION=$(R_VERSION) PLATFORM_ARCH=$(PLATFORM_ARCH) docker compose run --rm $*

print-platforms:
	@echo $(PLATFORMS)

# Helper for launching a bash session on a docker image of your choice. Defaults
# to "ubuntu:noble".
TARGET_IMAGE?=ubuntu:noble
bash:
	docker run --privileged=true -it --rm \
		-v $(CURDIR):/r-builds \
		-w /r-builds \
		${TARGET_IMAGE} /bin/bash

# macOS/Windows targets build CRAN binaries rather than compiling from source,
# so they don't use the Linux docker-compose pipeline. ARCH defaults to the host
# architecture for local dev; CI always sets it explicitly.
ARCH ?= $(shell uname -m)

build-r-macos:
	bash macos/build.sh $(R_VERSION) $(ARCH) output

test-r-macos:
	@rm -rf output/R-$(R_VERSION)
	tar xzf output/R-$(R_VERSION)-macos$(if $(filter arm64,$(ARCH)),-arm64).tar.gz -C output/
	bash macos/test.sh output/R-$(R_VERSION)

build-r-windows:
	powershell.exe -File windows/build.ps1 -Version $(R_VERSION) -OutputDir output

test-r-windows:
	powershell.exe -Command "Remove-Item -Recurse -Force -ErrorAction SilentlyContinue output/R-$(R_VERSION)-windows; Expand-Archive -Path output/R-$(R_VERSION)-windows.zip -DestinationPath output/R-$(R_VERSION)-windows -Force"
	powershell.exe -File windows/test.ps1 -RHome output/R-$(R_VERSION)-windows/R-$(R_VERSION)

.PHONY: docker-build docker-down print-platforms build-r-macos test-r-macos build-r-windows test-r-windows
