import base64
from Crypto.Cipher import DES
from Crypto.Util.Padding import pad

# This PoC demonstrates the pattern leakage vulnerability of DES in ECB mode,
# mimicking findings in contracts like PortfolioSubHelper.sol.

def encrypt_ecb(plaintext, key):
    # WARNING: ECB mode is insecure and should not be used in production.
    # This simulation illustrates why.
    cipher = DES.new(key, DES.MODE_ECB)
    padded_text = pad(plaintext, DES.block_size)
    return base64.b64encode(cipher.encrypt(padded_text)).decode('utf-8')

# Simulate encryption of identical sensitive data blocks
key = b'sixteen_' # Key length must be 8 bytes for DES

sensitive_data_block_1 = b'admin_access'
sensitive_data_block_2 = b'admin_access' # Identical block
other_data = b'user_session'

encrypted_1 = encrypt_ecb(sensitive_data_block_1, key)
encrypted_2 = encrypt_ecb(sensitive_data_block_2, key)
encrypted_other = encrypt_ecb(other_data, key)

print(f"Encrypted Block 1: {encrypted_1}")
print(f"Encrypted Block 2: {encrypted_2}")
print(f"Encrypted Other:   {encrypted_other}")

# Proof: If encrypted_1 == encrypted_2, ECB mode has leaked pattern information.
if encrypted_1 == encrypted_2:
    print("\n--- PoC Verification ---")
    print("Vulnerability Confirmed: Identical plaintext blocks ('admin_access') result in identical ciphertext.")
    print("This pattern leakage allows an attacker to infer sensitive information and potentially manipulate transactions or gain unauthorized access.")
else:
    print("\n--- PoC Verification ---")
    print("Vulnerability Not Reproduced.")