# auxmod

Two modules the stock kernel does not have, built from the phone's own kernel source
and config, plus a crash recorder.

| file | what it is |
| --- | --- |
| modules/macvlan.ko | macvlan links, for Droidspaces macvlan mode |
| modules/ntsync.ko | NT synchronisation primitives for Wine and Proton |

Load order is `macvlan`, `ntsync`. If one fails, the ones loaded in that run are
unloaded again and the failure, with the kernel's own error, is left in
`/data/auxmod/last-load.log`.

## What is not here, and why

IPv6 NAT. Its table, `CONFIG_IP6_NF_NAT`, is a module, but a module can only use
symbols the kernel exports, and this kernel does not export the ip6tables
registration API: `xt_register_target`, `ip6_tables_register` and `nf_nat_setup_info`
are absent from its export table because `CONFIG_TRIM_UNUSED_KSYMS` removed every
symbol nothing on the phone's own module list needs. `ip6table_nat.ko` would fail at
`insmod` with `Unknown symbol`, so it is not shipped. IPv6 NAT needs a kernel with
`CONFIG_IP6_NF_NAT` built in.

The MASQUERADE target itself is already in the stock kernel
(`CONFIG_NETFILTER_XT_TARGET_MASQUERADE=y`), and it registers for IPv6 as well as
IPv4, so the table is the only missing piece.

## What is on disk

```
/data/auxmod/last-load.log          one line per module for the current boot
/data/auxmod/load-failed            present only when a load failed
/data/auxmod/load-disabled          present only when the modules were stopped
/data/auxmod/boot-attempts          the bootloop counter
/data/auxmod/current-boot           path of this boot's directory
/data/auxmod/boots/<timestamp>/     info.txt, dmesg-early.txt, dmesg-late.txt,
                                    pstore-* copies of /sys/fs/pstore
/data/auxmod/uninstall.log
```

Five boots are kept; older ones are removed at post-fs-data. The pstore copies are
the important ones: they are the previous boot's panic records, taken before
anything can overwrite them.

## The bootloop guard

An `insmod` that panics the kernel never reaches the unload path, so a bad module
would cost a reboot every time. post-fs-data raises `/data/auxmod/boot-attempts`
before loading anything, and service.sh clears it once `sys.boot_completed` is 1. Two
boots in a row that never completed stop the next boot from loading anything at all,
and `/data/auxmod/load-disabled` says what happened, where the crash records are, and
how to try again: `rm /data/auxmod/load-disabled` and reboot.

## Removing it

`uninstall.sh` unloads in reverse order (ntsync, macvlan). A module in use refuses to
unload and that is reported rather than forced.
