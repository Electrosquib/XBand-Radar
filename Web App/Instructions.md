# Run the dashboard

For 32-bit ADI Kuiper, run `bash scripts/setup_kuiper.sh` first, then activate `.venv`. The Backprojection tab automatically uses NumPy on 32-bit Python; PyTorch/TorchBP are not required.

From the repository root with the virtual environment active:

```sh
python 'Web App/api.py'
```

Open `http://<pi-address>:5000/`. The app starts disconnected in simulator mode. Set the Phaser/Pluto URIs and RF parameters in Collection, apply settings, then connect. Start the optional positioning bridge explicitly from Positioning. No IMU is required; enter fixed antenna heading, tilt and lever arm.

See [the project README](../README.md) for installation, CPU TorchBP setup, phase qualification and data format. Hardware phase stability, timing and trajectory accuracy require measured validation.
