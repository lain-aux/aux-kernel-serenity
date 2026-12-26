# auxmod

Four modules the stock kernel does not have, built from the phone's own kernel
source and config, plus a crash recorder.

| file | what it is |
| --- | --- |
| modules/macvlan.ko | macvlan links, for Droidspaces macvlan mode |
| modules/ip6table_nat.ko | the IPv6 NAT table |
| modules/ip6t_MASQUERADE.ko | the IPv6 MASQUERADE target, which needs ip6table_nat |
| modules/ntsync.ko | NT synchronisation primitives for Wine and Proton |

`nf_conntrack`, `nf_nat`, `nf_defrag_ipv6`, `ip6_tables` and `x_tables` are built
into the stock kernel, so nothing here duplicates them.

Load order is `macvlan`, `ip6table_nat`, `ip6t_MASQUERADE`, `ntsync`. If one fails,
the ones loaded in that run are unloaded again and the failure, with the kernel's
own error, is left in `/data/auxmod/last-load.log`.

## What is on disk

```
/data/auxmod/last-load.log          one line per module for the current boot
/data/auxmod/load-failed            present only when a load failed
/data/auxmod/current-boot           path of this boot's directory
/data/auxmod/boots/<timestamp>/     info.txt, dmesg-early.txt, dmesg-late.txt,
                                    pstore-* copies of /sys/fs/pstore
/data/auxmod/uninstall.log
```

Five boots are kept; older ones are removed at post-fs-data. The pstore copies are
the important ones: they are the previous boot's panic records, taken before
anything can overwrite them.

## Removing it

`uninstall.sh` unloads in reverse order (ntsync, ip6t_MASQUERADE, ip6table_nat,
macvlan). A module in use refuses to unload and that is reported rather than forced.
