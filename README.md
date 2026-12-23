# PhoneDrop

Send files between a Windows PC and an iPhone over your own Wi-Fi. There is no app to install on the phone: scan a QR code and use Safari.

- PC to iPhone: pick files or folders, download them one by one or all as a ZIP
- iPhone to PC: pick photos or files on the phone, they are saved in `Downloads\PhoneDrop`
- Files keep their original bytes and go straight between the two devices
- Single file, Python standard library only

## Run

1. Install [Python 3](https://www.python.org/downloads/) (3.10 or newer).
2. Double-click `PhoneDrop.pyw`. You can also drag files onto it.
3. If Windows Firewall asks, choose **Allow** for the type of network you are on.
4. Scan the QR code with the iPhone camera. The phone must be on the same router as the PC.

## Good to know

- Downloads land in the iPhone's Files app. To move a photo or video to Photos, open it in Files, tap Share, then Save Image or Save Video.
- Keep the Safari page open and the screen on while sending from the phone.
- A single-file download can resume after an interruption. ZIP downloads and uploads start again.
- Speed depends on the Wi-Fi. Use the 5 GHz band where you can.

## Security

Each run creates a new random link, and only someone with that link can see or send files. Traffic is plain HTTP and is not encrypted, so use it only on a network you trust.
