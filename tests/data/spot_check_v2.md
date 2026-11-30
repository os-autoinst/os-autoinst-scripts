# Spot check of the disputed class (v2)

Rows where the model answered `Product bug` and the audited label says `Test issue`, lowest job id
first, with the evidence the verdict rests on. `Verdict` is filled by okurz (see
`--interview`), not derived from the label or from the model.

| Job | Test | Ticket | Failed by | Ticket summary | Signature | Verdict |
|---|---|---|---|---|---|---|
| [5977599](https://openqa.opensuse.org/tests/5977599) | textmode-extra@s390x-zVM-vswitch-l2 | poo#201789 | ./test_java.sh | Java migrates from u-a to libalternatives | none |  |
| [6005182](https://openqa.opensuse.org/tests/6005182) | kselftests-net@64bit | poo#202386 | tun_vnet_udptnl.6in6_5byte.send_gso_packet | [TW] multiple (new) tests fail in kselftests-net/tun | none |  |
| [6005584](https://openqa.opensuse.org/tests/6005584) | storage_fde@uefi-3G | poo#202368 | no failing step shown | agama: UI/workflow change to configure root password | none |  |
| [6006209](https://openqa.opensuse.org/tests/6006209) | textmode_extra_tests_networking@uefi-3G | poo#200000 | no failing step shown | [qe-core] Enhance sssd test to be run both as root and non-root | none |  |
| [6051781](https://openqa.opensuse.org/tests/6051781) | gnome@64bit-3G | poo#203262 | no candidate needle with tag(s) 'agama-root-login-password' | test fails in agama: reliability on drop down | needle-mismatch |  |
| [6059576](https://openqa.opensuse.org/tests/6059576) | gnome@ppc64le | poo#203406 | ./test.sh http://10.0.2.2:20083/YQqAe3Ei_uxFdH2W/data/graphicsmagick | test fails in graphicsMagick | none |  |
| [6073500](https://openqa.opensuse.org/tests/6073500) | bci_python_3.11_podman@uefi | poo#203544 | test_packaged_tox[bci/python:3.11 from registry.opensuse.org/opensuse/factory/totest/containers/opensuse/bci/python:3.11] | test fails in bci_test_podman (3.11) | none |  |
| [6098258](https://openqa.opensuse.org/tests/6098258) | yast2_gui@uefi | poo#192280 | no candidate needle with tag(s) 'yast2-bootloader-ui' | GNOME cleanup: Default gnome installation is without X11 pattern (e.g no xterm) | needle-mismatch |  |
| [6100313](https://openqa.opensuse.org/tests/6100313) | bci_registry_podman@uefi | poo#197435 | test_certificates_are_present[local-bci/bci-nano:latest from registry.opensuse.org/opensuse/factory/totest/containers/opensuse/bci/bci-nano:latest] | [BCI] test fails in bci_test_podman / valkey vs systemd | none |  |
| [6119374](https://openqa.opensuse.org/tests/6119374) | openqa_install_full+publish@uefi-4G | poo#204756 | no candidate needle with tag(s) 'openqa-present-test' | [openqa-in-openqa] test fails in tests due to SVT-AV1/ffmpeg size:S | needle-mismatch |  |
| [6139409](https://openqa.opensuse.org/tests/6139409) | gnome@32bit | poo#205077 | ./test.sh http://10.0.2.2:20273/Wtwxg3MH0uJ_e2mn/data/graphicsmagick | test fails in graphicsMagick: more cve closing down | none |  |
| [6147981](https://openqa.opensuse.org/tests/6147981) | textmode_extra_tests_utils@uefi | poo#199868 | zypper --terse vcmp 3.1.4.1 2.1.1 | test fails in libjpeg_turbo | none |  |
| [6152905](https://openqa.opensuse.org/tests/6152905) | textmode-extra@s390x-zVM-vswitch-l2 | poo#205314 | check password change minimum days handling | test fails in pam_sh: chage -m no longer supported | none |  |
| [6158077](https://openqa.opensuse.org/tests/6158077) | kde-live-wayland@64bit_virtio-4G | poo#205569 | no candidate needle with tag(s) 'sddm_desktopsession' | test fails in start_wayland_plasma5 | needle-mismatch |  |
| [6166781](https://openqa.opensuse.org/tests/6166781) | desktopapps-gnome-wayland@aarch64 | poo#199463 | no candidate needle with tag(s) 'nautilus-ftp-suse-com' | [gnome50] test fails in nautilus_cut_file | needle-mismatch |  |
| [6169648](https://openqa.opensuse.org/tests/6169648) | ltp_dio@64bit | boo#1275214 | dio04 | [QE] kernel BUG at fs/btrfs/ordered-data.c:260! Oops: invalid opcode: 0000 | crash |  |
| [6172844](https://openqa.opensuse.org/tests/6172844) | desktop_browsers_xfce@uefi-3G | poo#205860 | no candidate needle with tag(s) 'chrome-default-browser-query, authentication-required, desktop-runner-border' | test fails in chrome: New 'Terms of service' popup | needle-mismatch |  |
| [6214908](https://openqa.opensuse.org/tests/6214908) | blktests_nvme@64bit | poo#206997 | nvme::033::description	create and connect to an NVMeOF target with a passthru controller | test fails in nodev_tr_loop | none |  |
| [6234730](https://openqa.opensuse.org/tests/6234730) | xfce@64bit | poo#207567 | no failing step shown | lightdm is no longer strict on the VT expected by openQA (test fails in xterm) | none |  |
| [6269420](https://openqa.opensuse.org/tests/6269420) | jeos-nosb@uefi_virtio-2G | poo#208452 | no failing step shown | test fails in verify_efi_mok: SUT booted using unexpected efi binary | none |  |
