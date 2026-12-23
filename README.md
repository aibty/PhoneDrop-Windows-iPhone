# PhoneDrop: transfer files between Windows PC and iPhone over Wi-Fi

PhoneDrop is a free, open source tool that sends photos, videos and files from a Windows PC to an iPhone, and from the iPhone back to the PC, over your own Wi-Fi. Scan a QR code and use Safari. There is no iPhone app, cable, iTunes, cloud upload or account.

![PhoneDrop window on Windows with a QR code for the iPhone and a list of files to send](docs/phonedrop-windows.png)

## Features

- **PC to iPhone:** share files or whole folders, then download them one by one or all as a ZIP
- **iPhone to PC:** pick photos, videos or files in Safari and they are saved in `Downloads\PhoneDrop`
- **Local only:** files go straight between the two devices, not through the internet
- **Large files:** no size limit set by the tool, and single-file downloads can resume
- **Live progress and speed** while files are moving
- **Small:** one Python file, no packages to install

## Install and run on Windows

1. Install [Python](https://www.python.org/downloads/) 3.10 or newer.
2. [Download PhoneDrop as a ZIP](https://github.com/aibty/PhoneDrop-Windows-iPhone/archive/refs/heads/main.zip) and extract it.
3. Double-click `PhoneDrop.pyw`. If Windows Firewall asks, choose **Allow** for the type of network you are on.

## How to transfer files from PC to iPhone

1. Connect the iPhone to the same router as the PC.
2. Click **Add files** or **Add folder** in PhoneDrop, or drag files onto the `PhoneDrop.pyw` icon before opening it.
3. Scan the QR code with the iPhone camera and open the link.
4. Tap **Download**. The file is saved in the Files app, under Downloads.

To move a photo or video to the Photos app, open it in Files, tap Share, then **Save Image** or **Save Video**.

## How to transfer photos and videos from iPhone to PC

1. Scan the QR code with the iPhone camera.
2. Tap **Choose photos or files** and select what you want to send.
3. Keep the page open and the screen on until each file says "Saved on the PC".
4. Click **Open received files** on the PC.

<img src="docs/phonedrop-iphone-safari.png" width="300" alt="PhoneDrop page in a phone browser for sending photos to a PC and downloading files from it">

## FAQ

### Do I need to install an app on the iPhone?

No. The iPhone only needs its camera and Safari.

### Is it an AirDrop alternative for Windows?

It does a similar job for a Windows PC and an iPhone, but it works through a web page on your Wi-Fi. It does not use Apple's AirDrop.

### Does it need the internet?

No. Both devices need to be on the same local network, and that network does not need an internet connection.

### Does it reduce photo or video quality?

PhoneDrop does not compress or change files. When you pick from the photo library, iOS itself may convert the item first. To avoid that, choose **Options** in the iPhone's photo picker, where it is offered, and select the current or original format.

### Why is the transfer slow?

Speed depends on the Wi-Fi. Use the 5 GHz band, stay near the router, turn off Low Power Mode, and connect the PC by cable if you can.

### The page does not open on the iPhone. What should I check?

- The PhoneDrop window is open on the PC.
- The phone is on the same router and not on a guest network.
- VPN is off on both devices.
- Python is allowed through Windows Firewall.
- If PhoneDrop shows more than one address under the QR code, try another one.

### Is it safe?

Each run creates a new random link, and only someone with that link can see or send files. Traffic is plain HTTP and is not encrypted, so use PhoneDrop only on a network you trust.

## Contributing

Bug reports and ideas are welcome in [Issues](https://github.com/aibty/PhoneDrop-Windows-iPhone/issues).

## License

[MIT](LICENSE)
