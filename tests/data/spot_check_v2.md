# Spot check of the disputed class (v2)

Rows where the model answered `Product bug` and the audited label says `Test issue`, lowest job id
first. Read each job's log and fill the `Verdict` column with `product`, `test` or `infra`: the class
the job's own evidence supports, regardless of the label and of the model.

| Job | Test | Ticket | Signature | Verdict |
|---|---|---|---|
| [5977599](https://openqa.opensuse.org/tests/5977599) | textmode-extra@s390x-zVM-vswitch-l2 | poo#201789 | none | |
| [6005182](https://openqa.opensuse.org/tests/6005182) | kselftests-net@64bit | poo#202386 | none | |
| [6005584](https://openqa.opensuse.org/tests/6005584) | storage_fde@uefi-3G | poo#202368 | none | |
| [6006209](https://openqa.opensuse.org/tests/6006209) | textmode_extra_tests_networking@uefi-3G | poo#200000 | none | |
| [6051781](https://openqa.opensuse.org/tests/6051781) | gnome@64bit-3G | poo#203262 | needle-mismatch | |
| [6059576](https://openqa.opensuse.org/tests/6059576) | gnome@ppc64le | poo#203406 | none | |
| [6073500](https://openqa.opensuse.org/tests/6073500) | bci_python_3.11_podman@uefi | poo#203544 | none | |
| [6098258](https://openqa.opensuse.org/tests/6098258) | yast2_gui@uefi | poo#192280 | needle-mismatch | |
| [6100313](https://openqa.opensuse.org/tests/6100313) | bci_registry_podman@uefi | poo#197435 | none | |
| [6119374](https://openqa.opensuse.org/tests/6119374) | openqa_install_full+publish@uefi-4G | poo#204756 | needle-mismatch | |
| [6139409](https://openqa.opensuse.org/tests/6139409) | gnome@32bit | poo#205077 | none | |
| [6147981](https://openqa.opensuse.org/tests/6147981) | textmode_extra_tests_utils@uefi | poo#199868 | none | |
| [6152905](https://openqa.opensuse.org/tests/6152905) | textmode-extra@s390x-zVM-vswitch-l2 | poo#205314 | none | |
| [6158077](https://openqa.opensuse.org/tests/6158077) | kde-live-wayland@64bit_virtio-4G | poo#205569 | needle-mismatch | |
| [6166781](https://openqa.opensuse.org/tests/6166781) | desktopapps-gnome-wayland@aarch64 | poo#199463 | needle-mismatch | |
| [6169648](https://openqa.opensuse.org/tests/6169648) | ltp_dio@64bit | boo#1275214 | crash | |
| [6172844](https://openqa.opensuse.org/tests/6172844) | desktop_browsers_xfce@uefi-3G | poo#205860 | needle-mismatch | |
| [6214908](https://openqa.opensuse.org/tests/6214908) | blktests_nvme@64bit | poo#206997 | none | |
| [6234730](https://openqa.opensuse.org/tests/6234730) | xfce@64bit | poo#207567 | none | |
| [6269420](https://openqa.opensuse.org/tests/6269420) | jeos-nosb@uefi_virtio-2G | poo#208452 | none | |
