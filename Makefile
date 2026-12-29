SH_FILES ?= $(shell file --mime-type $$(git ls-files) test/*.t | sed -n 's/^\(.*\):.*text\/x-shellscript.*$$/\1/p')
SH_SHELLCHECK_FILES ?= $(shell file --mime-type * | sed -n 's/^\(.*\):.*text\/x-shellscript.*$$/\1/p')
PY_FILES ?= $(shell set -o pipefail; file --mime-type $$(git ls-files) | grep -E '.py:|text/x-script\.python|text/x-python' | cut -d: -f1)
COV_MODULES ?= $(shell grep -hoE 'SourceFileLoader.".[a-z0-9][a-z_0-9]*' tests/*.py | cut -d'"' -f2 | sort -u)
ISOLATE ?= 1
ifneq ($(ISOLATE),0)
UNSHARE := unshare -r -n
else
UNSHARE :=
endif
# Run tools through the locked uv environment by default; fall back to distribution packages on PATH
# if uv is missing or cannot be called. Override, e.g. PYTHON_RUN="" RUNNER="" to skip uv.
UV_AVAILABLE := $(shell uv --version >/dev/null 2>&1 && echo 1)
ifeq ($(UV_AVAILABLE),1)
PYTHON_RUN ?= uv run --locked
RUNNER ?= uv run --locked
else
$(warning uv not found or not callable; falling back to distribution packages, versions may differ from uv.lock)
PYTHON_RUN ?=
RUNNER ?=
endif

ifndef CI
include .setup.mk
endif

ifndef test
test := test/
ifdef GIT_STATUS_IS_CLEAN
test += xt/
endif
endif

PROVE ?= tools/prove_wrapper
BPAN := .bpan

#------------------------------------------------------------------------------
# User targets
#------------------------------------------------------------------------------
.PHONY: help
help: ## Show this help
	@grep -h -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | sort | awk 'BEGIN {FS = ":.*?## "}; {printf "\033[36m%-30s\033[0m %s\n", $$1, $$2}'

default: help

.PHONY: test
ifeq ($(CHECKSTYLE),0)
checkstyle_tests =
else
checkstyle_tests = checkstyle
endif
test: $(checkstyle_tests) test-unit ## Run style checks and unit tests

test-unit: test-bash test-python ## Run all unit tests (bash and python)

test-bash: $(BPAN) ## Run bash tests
	$(UNSHARE) "${PROVE}" -r $(if $v,-v )$(test)

.PHONY: test-python
test-python: ## Run python tests
	$(UNSHARE) $(PYTHON_RUN) py.test tests

test-online: ## Run tests that require online connection
	dry_run=1 bash -x ./openqa-label-known-issues-multi < ./tests/incompletes
	dry_run=1 ./trigger-openqa_in_openqa
	# Invalid JSON causes the job to abort with an error
	-tw_openqa_host=example.com dry_run=1 ./trigger-openqa_in_openqa

checkstyle: test-shellcheck test-yaml checkstyle-python check-code-health test-gitlint check-lock ## Run all style checks

shfmt: ## Format shell scripts
	shfmt -w ${SH_FILES}

.PHONY: check-file-command
check-file-command:
	@command -v file >/dev/null 2>&1 || (echo "Error: 'file' command is not installed. It is required to detect script languages." && false)

test-shellcheck: check-file-command ## Run shell script checks
	@which shfmt >/dev/null 2>&1 || echo "Command 'shfmt' not found, can not execute shell script formating checks"
	shfmt -d ${SH_FILES}
	@which shellcheck >/dev/null 2>&1 || echo "Command 'shellcheck' not found, can not execute shell script checks"
	if [ -n "${SH_SHELLCHECK_FILES}" ]; then shellcheck -x ${SH_SHELLCHECK_FILES}; fi

test-yaml: ## Run YAML syntax checks
	@which yamllint >/dev/null 2>&1 || echo "Command 'yamllint' not found, can not execute YAML syntax checks"
	yamllint --strict $$(git ls-files "*.yml" "*.yaml" ":!external/")

.PHONY: checkstyle-python
checkstyle-python: check-ruff check-conventions check-ty ## Run python style checks
check-ruff: check-file-command ## Run python style checks with ruff
	@which ruff >/dev/null 2>&1 || echo "Command 'ruff' not found, can not execute python style checks"
	@if [ -n "$(PY_FILES)" ]; then $(PYTHON_RUN) ruff format --check $(PY_FILES) && $(PYTHON_RUN) ruff check $(PY_FILES); fi

check-conventions: ## Check project conventions
	@if git grep -nE '^\s*@(unittest\.mock\.|mock\.)?patch' tests/; then \
		echo "Error: @patch decorator detected. Avoid to prevent argument ordering bugs."; \
		echo "   Fix: Use the 'mocker' fixture (pytest-mock) or a 'with patch():' context manager."; \
		exit 1; \
	fi
.PHONY: check-lock
check-lock: ## Verify uv.lock is in sync with pyproject.toml
ifeq ($(UV_AVAILABLE),1)
	uv lock --check
else
	@echo "Command 'uv' not found, can not verify that uv.lock is in sync with pyproject.toml"
endif

.PHONY: check-ty
check-ty: ## Run ty type checker
	$(PYTHON_RUN) ty check

check-code-health: ## Run code health checks (vulture)
	@echo "Checking code health…"
	@$(RUNNER) vulture $$(git ls-files "**.py") --min-confidence 80

.PHONY: test-with-coverage
test-with-coverage: ## Run python tests with coverage of the loaded root scripts and the llm-investigate package
	$(UNSHARE) $(RUNNER) pytest $(foreach m,$(COV_MODULES) openqa_llm_investigate,--cov=$(m)) --cov-report=term-missing tests/

.PHONY: install-python-deps
install-python-deps:
	@command -v uv >/dev/null 2>&1 || (echo "Command 'uv' not found, can not install the locked python dependencies" && false)
	uv sync --locked --extra dev

# gitlint skips fixup!/squash!/amend! commits by default (CC2 only runs with
# ignore-*-commits off), so the range check turns those defaults off; the
# commit-msg hook keeps them and still accepts `git commit --fixup`.
.PHONY: test-gitlint
test-gitlint: ## Run commit message checks using gitlint
	@command -v gitlint >/dev/null 2>&1 || (echo "Command 'gitlint' not found, can not execute commit message checks. Install with 'python3-gitlint' (openSUSE) or 'pip install gitlint-core'" && false)
	@BASES=$$(for i in upstream/master upstream/main origin/master origin/main master main; do git rev-parse --verify $$i 2>/dev/null; done ||:); \
	BASE=$$(git merge-base --independent $$BASES | head -n 1); \
	gitlint --commits "$$BASE..HEAD" \
		-c general.ignore-fixup-commits=false \
		-c general.ignore-squash-commits=false \
		-c general.ignore-fixup-amend-commits=false

.PHONY: tidy
tidy: check-file-command ## Format code and fix linting issues
	$(PYTHON_RUN) ruff format $(PY_FILES)
	$(PYTHON_RUN) ruff check --fix $(PY_FILES)

update-deps: ## Update dependencies package spec and cpanfile
	tools/update-deps --cpanfile cpanfile --specfile dist/rpm/os-autoinst-scripts-deps.spec

clean: ## Clean up generated files
	$(RM) job_post_response
	$(RM) -r $(BPAN)
	$(RM) -r .pytest_cache/
	$(RM) .coverage
	$(RM) -r htmlcov/
	find . -name __pycache__ | xargs -r $(RM) -r

install-systemd-local: ## Install contained systemd units for local use (not meant for packaging)
	install -d -m 755 "$(DESTDIR)"/etc/systemd/system
	for i in systemd/*.{service,timer}; do \
		install -m 644 $$i "$(DESTDIR)"/etc/systemd/system ;\
	done
	install -d -m 755 "$(DESTDIR)"/etc/systemd/user
	for i in systemd/user/*.{service,timer}; do \
		install -m 644 $$i "$(DESTDIR)"/etc/systemd/user ;\
	done
	find "$(DESTDIR)"/etc/systemd -name '*.service' -exec sed -i -e "s|/opt/os-autoinst-scripts|$(PWD)|g" {} \+

#------------------------------------------------------------------------------
# Internal targets
#------------------------------------------------------------------------------
$(BPAN):
	git clone https://github.com/bpan-org/bpan.git --depth 1 $@
