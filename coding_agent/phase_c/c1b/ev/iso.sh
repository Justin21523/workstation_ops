echo "--- ls /dev/dri"; ls -l /dev/dri
for n in renderD128 renderD129 renderD130 card0 card1 card2; do if [ -e /dev/dri/$n ]; then ( exec 3<>/dev/dri/$n ) 2>/dev/null && echo "$n: OPENED" || echo "$n: exists but open failed"; else echo "$n: absent"; fi; done
echo "--- eglinfo"; eglinfo -B 2>&1 | grep -iE "renderer|device|platform|vendor" | head -12
echo "--- vulkaninfo"; vulkaninfo --summary 2>&1 | grep -iE "deviceName|driverName|GPU[0-9]" | head
