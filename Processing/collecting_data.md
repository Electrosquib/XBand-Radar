For VNC:

In terminal: ssh -N -L 5901:127.0.0.1:5900 phaser.local

Then in VNC viewer (realvnc), use this address: 127.0.0.1:5901

password: analog

1. login
2. hostname -I, then find the ip address of the pi
3. cd sar_captures
4. python3 -m http.server 8000 (starts the http server)
5. go to pi address at port 8000 (http://169.254.233.202:8000) on your main computer

**First, run python sar_test.py, then manually move along the track. Ctr c to stop it.

Connecting to Pi:

### On PHASER (Raspberry Pi)

1. Find its Ethernet IP:
   ip -4 addr show eth0

Start the file server:
cd ~/pyadi-iio/examples/phaser/results

cd ~/Levi/

2. python3 -m http.server 8000

### On Mac

3. Open your browser and navigate to:
   http://169.254.233.202:8000
4. Click the CSV file to download it.

Note: The IP may change after rebooting. Use the new eth0 IP from step 1.

Press Ctrl+C on PHASER to stop the server.

**



cd ~/Levi
python capture_fast.py --seconds 10
