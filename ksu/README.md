# auxmod

One module the stock kernel does not have, built from the phone's own kernel source
and config, plus a crash recorder.

| file | what it is |
| --- | --- |
| modules/ntsync.ko | NT synchronisation primitives for Wine and Proton (`/dev/ntsync`) |

If it fails to load, the failure and the kernel's own error are left in
`/data/auxmod/last-load.log`.

## What is not here, and why

macvlan and IPv6 NAT, both for the same reason: a module can only use symbols the
kernel exports, and this kernel exports only what its own module set needs.
`CONFIG_TRIM_UNUSED_KSYMS` deletes every other export, so the symbols those two need
are simply not there:

* macvlan.ko needs `dev_forward_skb`, `__dev_forward_skb`, `dev_mc_add_excl`,
  `ip_check_defrag`, `ndo_dflt_fdb_dump`, `eth_header_cache` and
  `eth_header_cache_update`. None of the seven is exported, because `CONFIG_MACVLAN`
  is off on the phone.
* ip6table_nat.ko needs `xt_register_target`, `ip6_tables_register` and
  `nf_nat_setup_info`. None of the three is exported either.

Both would load and then die with `Unknown symbol`, so neither is shipped. They need a
kernel with `CONFIG_MACVLAN` and `CONFIG_IP6_NF_NAT` built in.

The IPv6 MASQUERADE target itself is already in the stock kernel
(`CONFIG_NETFILTER_XT_TARGET_MASQUERADE=y`, registering for IPv6 as well as IPv4), so
the table is the only missing piece there.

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

`uninstall.sh` unloads `ntsync`; a module in use refuses to unload and that is
reported rather than forced.
