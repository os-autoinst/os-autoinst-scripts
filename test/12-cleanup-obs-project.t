#!/usr/bin/env bash

source test/init

plan tests 17

dir=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
script="$dir/../cleanup-obs-project"
tmpdir=$(mktemp -d)
trap 'rm -rf "$tmpdir"' EXIT
log="$tmpdir/osc.log"
bin="$tmpdir/bin"
mkdir -p "$bin"

# '_common' requires these commands before it runs anything, and the real 'osc'
# must never be called, so the test provides its own client on PATH
cat > "$bin/osc" << 'STUB'
#!/usr/bin/env bash
printf '%s\n' "$*" >> "$OSC_LOG"
case $1 in
    ls)
        [[ ${OSC_FAIL:-} ]] && exit 1
        [[ ${OSC_EMPTY:-} ]] && exit 0
        printf '%s\n' ${OSC_LIST:-openQA os-autoinst something-test}
        ;;
esac
STUB
cat > "$bin/retry" << 'STUB'
#!/usr/bin/env bash
# '_common' wraps every client call, so pass the command through unchanged
while [[ $# -gt 0 && $1 != '--' ]]; do shift; done
[[ $# -gt 0 ]] || exit 1
shift
exec "$@"
STUB
cat > "$bin/openqa-cli" << 'STUB'
#!/usr/bin/env bash
exit 0
STUB
chmod +x "$bin/osc" "$bin/retry" "$bin/openqa-cli"

run_script() {
    : > "$log"
    PATH="$bin:$PATH" OSC_LOG="$log" "$script" "$@"
}

try run_script
is "$rc" 1 "no project is rejected"
has "$got" "Usage:" "the usage text is shown"

try run_script devel:openQA:testing
is "$rc" 2 "without --force the script refuses"
has "$got" "Refusing to delete packages of 'devel:openQA:testing'" "the refusal names the project"
has "$got" "os-autoinst" "the packages which would be deleted are listed"
hasnt "$(cat "$log")" "rdelete" "nothing is deleted without --force"

try run_script devel:openQA:testing 'I am sure'
is "$rc" 2 "the former confirmation string no longer deletes"
hasnt "$(cat "$log")" "rdelete" "still nothing is deleted"

try run_script --force devel:openQA:testing
is "$rc" 0 "--force deletes the packages"
has "$(cat "$log")" "rdelete -m Cleaning up openQA to allow triggering new jobs (cleanup-obs-project) devel:openQA:testing openQA" "the delete comment names the run"
hasnt "$(cat "$log")" "something-test" "packages ending in -test are kept"

export OSC_FAIL=1
try run_script --force devel:openQA:testing
is "$rc" 1 "a failed listing is fatal"
hasnt "$(cat "$log")" "rdelete" "nothing is deleted after a failed listing"
unset OSC_FAIL

export OSC_EMPTY=1
try run_script --force devel:openQA:testing
is "$rc" 0 "an empty project is not an error"
has "$got" "contains no packages" "the empty project is reported"
unset OSC_EMPTY

source "$dir/../_common"
mock_osc() {
    case $1 in
        ls) printf '%s\n' openQA ;;
        *) echo "$@" ;;
    esac
}
osc=mock_osc
BUILD_TAG=jenkins-trigger-openQA_in_openQA-TW-42
try delete_packages_from_obs_project devel:openQA:testing
has "$got" "(jenkins-trigger-openQA_in_openQA-TW-42)" "a pipeline run records its build tag"
unset BUILD_TAG
try delete_packages_from_obs_project devel:openQA:testing
has "$got" "(manual)" "a run without a build tag is marked as manual"
