import qrcode

def generate_text_qr(text_data, filename="text_qr.png"):
    """
    Generates a QR code embedded with text data.
    """
    # 1. Initialize the QRCode configuration object
    qr = qrcode.QRCode(
        version=1,  # Controls the size of the QR code (1 to 40)
        error_correction=qrcode.constants.ERROR_CORRECT_H,  # High error correction (approx 30% recovery)
        box_size=10,  # Pixel dimensions of each individual box
        border=4,  # Border thickness in boxes
    )
    
    # 2. Add the text data to the object
    qr.add_data(text_data)
    
    # 3. Optimize structure to fit the provided data dimensions
    qr.make(fit=True)
    
    # 4. Compile the visual image matrix
    qr_img = qr.make_image(fill_color="black", back_color="white")
    
    # 5. Export to disk
    qr_img.save(filename)
    print(f"Success! QR code embedding your text saved to: {filename}")

if __name__ == "__main__":
    # Insert any plain text, string, or URL here
    embedded_text = "user-001"
    
    generate_text_qr(embedded_text)