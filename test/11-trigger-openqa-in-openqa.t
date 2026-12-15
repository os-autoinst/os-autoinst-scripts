#!/usr/bin/env bash

source test/init

plan tests 18
dir=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)

source "$dir/../trigger-openqa_in_openqa"

tmpdir=$(mktemp -d)
trap 'rm -rf "$tmpdir"' EXIT
cd "$tmpdir" || exit 1

# like 'try' but runs in the current shell so changes of global variables made
# by the tested function are visible
run() {
    local out=$tmpdir/output
    rc=0
    "$@" > "$out" 2>&1 || rc=$?
    got=$(cat "$out")
}

# avoid touching real checkouts and changelogs
last_revision() { echo 42; }
sync_changesrevision() { :; }
debug_osc() { :; }

# 'osc ls' failing must not be mistaken for an empty staging project: releasing
# in that case would override the snapshot another pipeline is still testing
mock_osc_ls_failure() { return 1; }
osc=mock_osc_ls_failure
run create_devel_openqa_snapshot
is "$rc" 1 "create_devel_openqa_snapshot aborts when 'osc ls' fails"
like "$got" "Failed to list packages in 'devel:openQA:testing'" "logs why nothing is released"
is "$([[ -e job_post_staging_packages ]] && echo yes || echo no)" no "no packages recorded on 'osc ls' failure"

# an occupied staging project must not be overridden
mock_osc_occupied() {
    case "$1" in
        ls)
            case "$2" in
                devel:openQA:tested) printf '%s\n' openQA os-autoinst ;;
                devel:openQA:testing) printf '%s\n' openQA ;;
            esac
            ;;
        *) return 1 ;;
    esac
}
osc=mock_osc_occupied
run create_devel_openqa_snapshot
is "$rc" 0 "create_devel_openqa_snapshot succeeds for an occupied staging project"
is "$staging_project" "devel:openQA" "tests are triggered from the source project instead"
has "$got" "still contains packages" "logs that the staging project is not used"
has "$(cat job_post_skip_submission)" "Only triggering tests from devel:openQA" "writes the skip reason for the submission"

# a package which is not ready must roll back only what this run released and
# must not leave the tests pointing to the project it just emptied
rm -f job_post_skip_submission job_post_staging_packages
staging_project=devel:openQA:testing
mock_osc_not_ready() {
    case "$1" in
        ls)
            case "$2" in
                devel:openQA:tested) printf '%s\n' openQA os-autoinst ;;
                devel:openQA:testing) : ;;
            esac
            ;;
        results)
            case "$8" in
                openQA) echo -e "openSUSE_Tumbleweed\tx86_64\tsucceeded" ;;
                *) echo -e "openSUSE_Tumbleweed\tx86_64\tbuilding" ;;
            esac
            ;;
        api)
            case "$2" in
                /source/devel:openQA:testing/openQA) printf '%s\n' '<directory name="openQA" srcmd5="abc123"></directory>' ;;
                *) return 1 ;;
            esac
            ;;
        release) echo "RELEASE $*" ;;
        rdelete) echo "RDELETE $4 $5" ;;
        *) return 1 ;;
    esac
}
osc=mock_osc_not_ready
run create_devel_openqa_snapshot
is "$rc" 0 "create_devel_openqa_snapshot succeeds when a package is not ready"
has "$got" "Released 'devel:openQA:testing/openQA' at revision 'abc123'" "records the released revision"
hasnt "$got" "RELEASE --no-delay --target-project devel:openQA:testing --target-repository=openSUSE_Tumbleweed -r openSUSE_Tumbleweed -a x86_64 devel:openQA/os-autoinst" "does not release packages which are not ready"
has "$got" "RDELETE devel:openQA:testing openQA" "rolls back the packages released by this run"
hasnt "$got" "RDELETE devel:openQA:testing os-autoinst" "does not delete packages this run did not release"
is "$staging_project" "devel:openQA" "tests are triggered from the source project after the rollback"
is "$([[ -e job_post_staging_packages ]] && echo yes || echo no)" no "removes the manifest after the rollback"
has "$(cat job_post_skip_submission)" "not yet ready for release" "writes the skip reason for the submission"

# a manifest entry is only deleted as long as the project still contains the
# released revision (a concurrent pipeline may have released a newer one)
mock_osc_changed_revision() {
    case "$1" in
        api) printf '%s\n' '<directory srcmd5="newer"></directory>' ;;
        rdelete) echo "RDELETE $4 $5" ;;
        *) return 1 ;;
    esac
}
osc=mock_osc_changed_revision
manifest=$tmpdir/manifest
echo "devel:openQA:testing openQA abc123" > "$manifest"
run delete_packages_from_staging_manifest "$manifest"
is "$rc" 0 "delete_packages_from_staging_manifest succeeds for a changed revision"
has "$got" "Not deleting 'devel:openQA:testing/openQA' anymore" "keeps revisions which were released afterwards"
hasnt "$got" "RDELETE" "does not delete a package which was released afterwards"
