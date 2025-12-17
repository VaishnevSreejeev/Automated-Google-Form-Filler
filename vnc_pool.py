
import subprocess
import time
import sys
import os
import signal

# Configuration
NUM_DISPLAYS = 3
START_DISPLAY = 10
START_PORT = 5910
RESOLUTION = "1280x800x24"

processes = []

def start_display(index):
    display = f":{START_DISPLAY + index}"
    port = START_PORT + index
    
    print(f"Starting VNC Stack for Display {display} on Port {port}...")

    # 1. Xvfb
    xvfb_cmd = [
        "/usr/bin/Xvfb", display, 
        "-screen", "0", RESOLUTION
    ]
    xvfb = subprocess.Popen(xvfb_cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    processes.append(xvfb)
    time.sleep(1) # Wait for X server

    # 2. Fluxbox
    fluxbox_env = os.environ.copy()
    fluxbox_env["DISPLAY"] = display
    fluxbox_cmd = ["/usr/bin/fluxbox", "-display", display]
    fluxbox = subprocess.Popen(fluxbox_cmd, env=fluxbox_env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    processes.append(fluxbox)

    # 3. x11vnc
    x11vnc_cmd = [
        "/usr/bin/x11vnc", 
        "-display", display,
        "-rfbport", str(port),
        "-forever", "-shared", "-nopw"
    ]
    x11vnc = subprocess.Popen(x11vnc_cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    processes.append(x11vnc)
    
    print(f"Display {display} ready.")

def cleanup(signum, frame):
    print("Stopping VNC Pool...")
    for p in processes:
        p.terminate()
    sys.exit(0)

if __name__ == "__main__":
    signal.signal(signal.SIGTERM, cleanup)
    signal.signal(signal.SIGINT, cleanup)

    print(f"Initializing VNC Pool with {NUM_DISPLAYS} slots...")
    
    for i in range(NUM_DISPLAYS):
        start_display(i)

    print("VNC Pool Running. Press Ctrl+C to stop.")
    
    # Keep alive
    while True:
        time.sleep(10)
