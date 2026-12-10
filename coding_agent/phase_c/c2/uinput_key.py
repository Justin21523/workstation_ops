"""press a key chord through /dev/uinput (virtual keyboard). Used ONLY to press the global shortcut that triggers agent-kill (4d). usage: uinput_key.py 125 29 42 37"""
import os, sys, time, struct, fcntl
UI_SET_EVBIT, UI_SET_KEYBIT, UI_DEV_SETUP, UI_DEV_CREATE, UI_DEV_DESTROY = 0x40045564, 0x40045565, 0x405c5503, 0x5501, 0x5502
def ev(fd, t, c, v): os.write(fd, struct.pack("llHHi", 0, 0, t, c, v))
def chord(keys, hold=0.15):
    fd = os.open("/dev/uinput", os.O_WRONLY | os.O_NONBLOCK)
    fcntl.ioctl(fd, UI_SET_EVBIT, 1)
    for k in keys: fcntl.ioctl(fd, UI_SET_KEYBIT, k)
    fcntl.ioctl(fd, UI_DEV_SETUP, struct.pack("HHHH80sI", 3, 0x1234, 0x5678, 1, b"c2f-shortcut-test", 0))
    fcntl.ioctl(fd, UI_DEV_CREATE); time.sleep(0.6)      # let KWin pick the device up
    t0 = time.time()
    for k in keys: ev(fd, 1, k, 1); ev(fd, 0, 0, 0)
    time.sleep(hold)
    for k in reversed(keys): ev(fd, 1, k, 0); ev(fd, 0, 0, 0)
    time.sleep(0.2); fcntl.ioctl(fd, UI_DEV_DESTROY); os.close(fd)
    return t0
if __name__ == "__main__": print(chord([int(x) for x in sys.argv[1:]]))
