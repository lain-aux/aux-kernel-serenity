#!/system/bin/sh
# auxmod, install time. Nothing to configure: the module only needs its files in
# place and its scripts executable.
[ -n "$MODPATH" ] || MODPATH=${0%/*}
chmod 0755 "$MODPATH"/*.sh 2>/dev/null
chmod 0644 "$MODPATH"/modules/*.ko 2>/dev/null
command -v ui_print >/dev/null 2>&1 && \
  ui_print "- auxmod: macvlan, IPv6 NAT and ntsync for the stock 6.18.21 kernel"
command -v ui_print >/dev/null 2>&1 && \
  ui_print "- state and crash records: /data/auxmod"
exit 0
