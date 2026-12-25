.PHONY: all build build-local push test plugin codeql build-base update-local-dist build-web-local

VER := $(shell git branch --show-current)
VER_TAG := $(subst /,-,$(VER))
IMAGE := poxenstudio/mybooks:$(VER)
REPO1 := poxenstudio/mybooks:latest
TAG1 := poxenstudio/mybooks:server-side-render
TAG2 := poxenstudio/mybooks:server-side-render-$(VER)
BASE_IMAGE := poxenstudio/mybooks_base:$(VER_TAG)
BASE_REPO1 := poxenstudio/mybooks_base:latest
LOCAL_CONTAINER ?= mybooks-mybooks-1
LOCAL_APP_DIR ?= /var/www/mybooks/app
# Override with DOCKER_REGISTRY=docker.io to bypass the local pull-through mirror.
DOCKER_REGISTRY ?= dockerproxy.net
BUILDER := shukubuilder
ARCH := $(shell uname -m)
PLATFORM ?= linux/$(shell if [ "$(ARCH)" = "x86_64" ]; then echo "amd64"; elif [ "$(ARCH)" = "aarch64" ] || [ "$(ARCH)" = "arm64" ]; then echo "arm64"; else echo "amd64"; fi)

$(info Building for platform: $(PLATFORM))
$(info Building image: $(IMAGE))
$(info Building tag1: $(TAG1))
$(info Building tag2: $(TAG2))


all: build up

build:
	docker build --pull --platform=$(PLATFORM) --no-cache=false --build-arg DOCKER_REGISTRY=$(DOCKER_REGISTRY) --build-arg BUILD_COUNTRY=CN --build-arg GIT_VERSION=$(VER) \
		-f Dockerfile -t $(IMAGE) -t $(REPO1) --target production --load .

# 本地构建：不拉取远端 base，直接使用本地的 poxenstudio/mybooks_base:latest
build-local:
	docker build --platform=$(PLATFORM) \
		--build-arg DOCKER_REGISTRY=$(DOCKER_REGISTRY) --build-arg BUILD_COUNTRY=CN --build-arg GIT_VERSION=$(VER) \
		--build-arg BASE_IMAGE=$(BASE_REPO1) \
		-f Dockerfile -t $(IMAGE) -t $(REPO1) --target production .

push:
	docker push $(IMAGE)
	docker push $(REPO1)

update-local-dist:
	docker exec $(LOCAL_CONTAINER) sh -c 'cd $(LOCAL_APP_DIR) && test -f .output/public/index.html && rm -rf dist && ln -s .output/public dist'

build-web-local:
	cd app && npm run generate
	$(MAKE) update-local-dist

# 初始化多架构构建环境（Linux必须要运行一次），不要使用snap安装的docker
setup-multiarch:
	docker run --privileged --rm tonistiigi/binfmt --install all
	docker buildx create --use --name $(BUILDER) || docker buildx use $(BUILDER)
	docker buildx inspect $(BUILDER) --bootstrap


# 使用当前系统架构构建基础镜像
build-base:
	docker buildx build --pull --platform=$(PLATFORM) \
		--build-arg DOCKER_REGISTRY=$(DOCKER_REGISTRY) --build-arg BUILD_COUNTRY=CN \
		-f Dockerfile.base -t $(BASE_IMAGE) -t $(BASE_REPO1) \
		--load .

# 构建并推送基础镜像多架构版本（ubuntu + 系统包 + python依赖 + calibre补丁）
# 仅在 requirements.txt / calibre补丁 / 系统包变更时需重新构建
build-base-multiarch:
	docker buildx build --pull --platform=linux/amd64,linux/arm64 \
		--builder $(BUILDER) \
		--build-arg DOCKER_REGISTRY=$(DOCKER_REGISTRY) --build-arg BUILD_COUNTRY=CN \
		-f Dockerfile.base -t $(BASE_IMAGE) -t $(BASE_REPO1) \
		--load .

# 构建并推送多架构镜像（同时支持 amd64 和 arm64）
build-multiarch:
	docker buildx build --pull --platform=linux/amd64,linux/arm64 \
		--builder $(BUILDER) \
		--build-arg DOCKER_REGISTRY=$(DOCKER_REGISTRY) --build-arg BUILD_COUNTRY=CN --build-arg GIT_VERSION=$(VER) \
		-f Dockerfile -t $(IMAGE) -t $(REPO1) \
		--target production --push .

# 仅构建多架构镜像到本地缓存（不推送）
build-multiarch-local:
	docker buildx build --pull --platform=linux/amd64,linux/arm64 \
		--builder $(BUILDER) \
		--build-arg DOCKER_REGISTRY=$(DOCKER_REGISTRY) --build-arg BUILD_COUNTRY=CN --build-arg GIT_VERSION=$(VER) \
		-f Dockerfile -t $(IMAGE) -t $(REPO1) \
		--target production --load .

lint:
	flake8 webserver --count --select=E9,F63,F7,F82 --show-source --statistics --exclude epub_to_audio,test
	flake8 webserver --count --statistics --config .style.yapf --exclude epub_to_audio,test

pytest: lint
	pytest tests

# CodeQL 静态检查（复现 GitHub Code Scanning 的告警，如 py/path-injection）
# 依赖 CodeQL CLI：https://github.com/github/codeql-action/releases
# 非 PATH 安装时用 `make codeql CODEQL=/path/to/codeql` 指定
CODEQL ?= codeql
CODEQL_DIR ?= build/codeql
CODEQL_DB ?= $(CODEQL_DIR)/db
CODEQL_SARIF ?= $(CODEQL_DIR)/results.sarif
CODEQL_THREADS ?= 0
CODEQL_SUITE ?= codeql/python-queries:codeql-suites/python-security-extended.qls

codeql:
	@command -v $(CODEQL) >/dev/null 2>&1 || { \
		echo "codeql not found, download from https://github.com/github/codeql-action/releases"; exit 1; }
	@mkdir -p $(CODEQL_DIR)
	$(CODEQL) database create $(CODEQL_DB) --language=python --build-mode=none \
		--source-root=$(CURDIR) --overwrite
	$(CODEQL) database analyze $(CODEQL_DB) $(CODEQL_SUITE) \
		--format=sarif-latest --output=$(CODEQL_SARIF) --threads=$(CODEQL_THREADS)
	@echo "CodeQL SARIF report: $(CODEQL_SARIF)"

PLUGIN_DIR := koreader_plugin/mybooks.koplugin
PLUGIN_OUT := koreader_plugin/dist/mybooks_koplugin.zip

plugin:
	@mkdir -p $(dir $(PLUGIN_OUT))
	@rm -f $(PLUGIN_OUT)
	@cd koreader_plugin && zip -rq $(abspath $(PLUGIN_OUT)) mybooks.koplugin -x "*.DS_Store" "*.git*"
	@echo "Built $(PLUGIN_OUT)"

up:
	docker compose up

down:
	docker compose stop
