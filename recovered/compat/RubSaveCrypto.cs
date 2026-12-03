// Clean-room pure-C# AES-256-CBC + PKCS7 helper for Rubinite's ENC1: save format.
// Zero System.Security.Cryptography dependency (for clean dn2cpp AOT on PC and PS Vita).
// Plaintext JSON inputs pass through unchanged on Decrypt, matching SaveCrypto.Decrypt.
//
// Copyright (c) 2026 xob0t (MIT License).

using System;
using System.Text;

namespace RubCompat
{
    public static class RubSaveCrypto
    {
        public const string Header = "ENC1:";

        // Rubinite's shipped SaveCrypto AES-256 key (32 bytes).
        static readonly byte[] DefaultKey = new byte[32]
        {
            122, 196, 30, 147, 82, 189, 8, 111, 225, 57,
            167, 76, 208, 43, 149, 104, 63, 194, 26, 132,
            119, 222, 5, 155, 70, 177, 140, 35, 240, 93,
            169, 48
        };

        static readonly byte[] SBox = new byte[256]
        {
            0x63,0x7c,0x77,0x7b,0xf2,0x6b,0x6f,0xc5,0x30,0x01,0x67,0x2b,0xfe,0xd7,0xab,0x76,
            0xca,0x82,0xc9,0x7d,0xfa,0x59,0x47,0xf0,0xad,0xd4,0xa2,0xaf,0x9c,0xa4,0x72,0xc0,
            0xb7,0xfd,0x93,0x26,0x36,0x3f,0xf7,0xcc,0x34,0xa5,0xe5,0xf1,0x71,0xd8,0x31,0x15,
            0x04,0xc7,0x23,0xc3,0x18,0x96,0x05,0x9a,0x07,0x12,0x80,0xe2,0xeb,0x27,0xb2,0x75,
            0x09,0x83,0x2c,0x1a,0x1b,0x6e,0x5a,0xa0,0x52,0x3b,0xd6,0xb3,0x29,0xe3,0x2f,0x84,
            0x53,0xd1,0x00,0xed,0x20,0xfc,0xb1,0x5b,0x6a,0xcb,0xbe,0x39,0x4a,0x4c,0x58,0xcf,
            0xd0,0xef,0xaa,0xfb,0x43,0x4d,0x33,0x85,0x45,0xf9,0x02,0x7f,0x50,0x3c,0x9f,0xa8,
            0x51,0xa3,0x40,0x8f,0x92,0x9d,0x38,0xf5,0xbc,0xb6,0xda,0x21,0x10,0xff,0xf3,0xd2,
            0xcd,0x0c,0x13,0xec,0x5f,0x97,0x44,0x17,0xc4,0xa7,0x7e,0x3d,0x64,0x5d,0x19,0x73,
            0x60,0x81,0x4f,0xdc,0x22,0x2a,0x90,0x88,0x46,0xee,0xb8,0x14,0xde,0x5e,0x0b,0xdb,
            0xe0,0x32,0x3a,0x0a,0x49,0x06,0x24,0x5c,0xc2,0xd3,0xac,0x62,0x91,0x95,0xe4,0x79,
            0xe7,0xc8,0x37,0x6d,0x8d,0xd5,0x4e,0xa9,0x6c,0x56,0xf4,0xea,0x65,0x7a,0xae,0x08,
            0xba,0x78,0x25,0x2e,0x1c,0xa6,0xb4,0xc6,0xe8,0xdd,0x74,0x1f,0x4b,0xbd,0x8b,0x8a,
            0x70,0x3e,0xb5,0x66,0x48,0x03,0xf6,0x0e,0x61,0x35,0x57,0xb9,0x86,0xc1,0x1d,0x9e,
            0xe1,0xf8,0x98,0x11,0x69,0xd9,0x8e,0x94,0x9b,0x1e,0x87,0xe9,0xce,0x55,0x28,0xdf,
            0x8c,0xa1,0x89,0x0d,0xbf,0xe6,0x42,0x68,0x41,0x99,0x2d,0x0f,0xb0,0x54,0xbb,0x16
        };

        static readonly byte[] InvSBox = new byte[256];
        static readonly byte[] DefaultRoundKeys;

        static RubSaveCrypto()
        {
            for (int i = 0; i < 256; i++) InvSBox[SBox[i]] = (byte)i;
            DefaultRoundKeys = ExpandKey256(DefaultKey);
        }

        public static string Encrypt(string plainText)
        {
            if (string.IsNullOrEmpty(plainText)) return plainText;
            try
            {
                return EncryptWithIv(plainText, Guid.NewGuid().ToByteArray());
            }
            catch
            {
                // Match shipped SaveCrypto.Encrypt: fall back to plaintext if encryption fails.
                return plainText;
            }
        }

        public static string EncryptWithIv(string plainText, byte[] iv)
        {
            if (string.IsNullOrEmpty(plainText)) return plainText;
            if (iv == null || iv.Length != 16) throw new ArgumentException("IV must be 16 bytes", "iv");
            byte[] plain = Encoding.UTF8.GetBytes(plainText);
            byte[] cipher = EncryptCbc(plain, DefaultRoundKeys, iv);
            byte[] payload = new byte[16 + cipher.Length];
            Buffer.BlockCopy(iv, 0, payload, 0, 16);
            Buffer.BlockCopy(cipher, 0, payload, 16, cipher.Length);
            return Header + Convert.ToBase64String(payload);
        }

        public static string Decrypt(string content)
        {
            if (string.IsNullOrEmpty(content) || !content.StartsWith(Header, StringComparison.Ordinal))
                return content;
            byte[] payload = Convert.FromBase64String(content.Substring(Header.Length));
            if (payload.Length < 32 || (payload.Length - 16) % 16 != 0)
                throw new FormatException("Invalid ENC1 payload length: " + payload.Length);
            byte[] iv = new byte[16];
            Buffer.BlockCopy(payload, 0, iv, 0, 16);
            byte[] plain = DecryptCbc(payload, 16, payload.Length - 16, DefaultRoundKeys, iv);
            return Encoding.UTF8.GetString(plain);
        }

        // Low-level AES-256-CBC helpers (also usable directly for FIPS-197 unit tests).
        public static byte[] EncryptCbc(byte[] plain, byte[] roundKeys, byte[] iv)
        {
            int pad = 16 - (plain.Length % 16);
            int total = plain.Length + pad;
            byte[] padded = new byte[total];
            Buffer.BlockCopy(plain, 0, padded, 0, plain.Length);
            for (int i = plain.Length; i < total; i++) padded[i] = (byte)pad;

            byte[] output = new byte[total];
            byte[] prev = new byte[16];
            byte[] block = new byte[16];
            Buffer.BlockCopy(iv, 0, prev, 0, 16);

            for (int off = 0; off < total; off += 16)
            {
                for (int i = 0; i < 16; i++) block[i] = (byte)(padded[off + i] ^ prev[i]);
                EncryptBlock(block, roundKeys);
                Buffer.BlockCopy(block, 0, output, off, 16);
                Buffer.BlockCopy(block, 0, prev, 0, 16);
            }
            return output;
        }

        public static byte[] DecryptCbc(byte[] cipher, int offset, int length, byte[] roundKeys, byte[] iv)
        {
            if (length <= 0 || (length & 15) != 0) throw new FormatException("Invalid ciphertext block length");
            byte[] output = new byte[length];
            byte[] prev = new byte[16];
            byte[] block = new byte[16];
            Buffer.BlockCopy(iv, 0, prev, 0, 16);

            for (int off = 0; off < length; off += 16)
            {
                Buffer.BlockCopy(cipher, offset + off, block, 0, 16);
                DecryptBlock(block, roundKeys);
                for (int i = 0; i < 16; i++) output[off + i] = (byte)(block[i] ^ prev[i]);
                Buffer.BlockCopy(cipher, offset + off, prev, 0, 16);
            }

            int pad = output[length - 1];
            if (pad < 1 || pad > 16) throw new FormatException("Invalid PKCS7 padding");
            for (int i = length - pad; i < length; i++)
                if (output[i] != pad) throw new FormatException("Invalid PKCS7 padding byte");

            byte[] unpadded = new byte[length - pad];
            Buffer.BlockCopy(output, 0, unpadded, 0, unpadded.Length);
            return unpadded;
        }

        public static byte[] ExpandKey256(byte[] key)
        {
            if (key == null || key.Length != 32) throw new ArgumentException("AES-256 key must be 32 bytes", "key");
            byte[] rk = new byte[240]; // 15 round keys * 16 bytes
            Buffer.BlockCopy(key, 0, rk, 0, 32);
            byte rcon = 1;
            int bytes = 32;
            while (bytes < 240)
            {
                byte t0 = rk[bytes - 4], t1 = rk[bytes - 3], t2 = rk[bytes - 2], t3 = rk[bytes - 1];
                if ((bytes & 31) == 0)
                {
                    byte rot = t0;
                    t0 = (byte)(SBox[t1] ^ rcon);
                    t1 = SBox[t2];
                    t2 = SBox[t3];
                    t3 = SBox[rot];
                    rcon = Mul2(rcon);
                }
                else if ((bytes & 31) == 16)
                {
                    t0 = SBox[t0]; t1 = SBox[t1]; t2 = SBox[t2]; t3 = SBox[t3];
                }
                rk[bytes] = (byte)(rk[bytes - 32] ^ t0);
                rk[bytes + 1] = (byte)(rk[bytes - 31] ^ t1);
                rk[bytes + 2] = (byte)(rk[bytes - 30] ^ t2);
                rk[bytes + 3] = (byte)(rk[bytes - 29] ^ t3);
                bytes += 4;
            }
            return rk;
        }

        public static void EncryptBlock(byte[] s, byte[] rk)
        {
            AddRoundKey(s, rk, 0);
            for (int round = 1; round <= 13; round++)
            {
                for (int i = 0; i < 16; i++) s[i] = SBox[s[i]];
                ShiftRows(s);
                MixColumns(s);
                AddRoundKey(s, rk, round * 16);
            }
            for (int i = 0; i < 16; i++) s[i] = SBox[s[i]];
            ShiftRows(s);
            AddRoundKey(s, rk, 14 * 16);
        }

        public static void DecryptBlock(byte[] s, byte[] rk)
        {
            AddRoundKey(s, rk, 14 * 16);
            for (int round = 13; round >= 1; round--)
            {
                InvShiftRows(s);
                for (int i = 0; i < 16; i++) s[i] = InvSBox[s[i]];
                AddRoundKey(s, rk, round * 16);
                InvMixColumns(s);
            }
            InvShiftRows(s);
            for (int i = 0; i < 16; i++) s[i] = InvSBox[s[i]];
            AddRoundKey(s, rk, 0);
        }

        static void AddRoundKey(byte[] s, byte[] rk, int off)
        {
            for (int i = 0; i < 16; i++) s[i] ^= rk[off + i];
        }

        static void ShiftRows(byte[] s)
        {
            byte t;
            t = s[1]; s[1] = s[5]; s[5] = s[9]; s[9] = s[13]; s[13] = t;
            t = s[2]; s[2] = s[10]; s[10] = t;
            t = s[6]; s[6] = s[14]; s[14] = t;
            t = s[15]; s[15] = s[11]; s[11] = s[7]; s[7] = s[3]; s[3] = t;
        }

        static void InvShiftRows(byte[] s)
        {
            byte t;
            t = s[13]; s[13] = s[9]; s[9] = s[5]; s[5] = s[1]; s[1] = t;
            t = s[2]; s[2] = s[10]; s[10] = t;
            t = s[6]; s[6] = s[14]; s[14] = t;
            t = s[3]; s[3] = s[7]; s[7] = s[11]; s[11] = s[15]; s[15] = t;
        }

        static void MixColumns(byte[] s)
        {
            for (int c = 0; c < 16; c += 4)
            {
                byte a0 = s[c], a1 = s[c + 1], a2 = s[c + 2], a3 = s[c + 3];
                byte x = (byte)(a0 ^ a1 ^ a2 ^ a3);
                s[c] = (byte)(a0 ^ x ^ Mul2((byte)(a0 ^ a1)));
                s[c + 1] = (byte)(a1 ^ x ^ Mul2((byte)(a1 ^ a2)));
                s[c + 2] = (byte)(a2 ^ x ^ Mul2((byte)(a2 ^ a3)));
                s[c + 3] = (byte)(a3 ^ x ^ Mul2((byte)(a3 ^ a0)));
            }
        }

        static void InvMixColumns(byte[] s)
        {
            for (int c = 0; c < 16; c += 4)
            {
                byte a0 = s[c], a1 = s[c + 1], a2 = s[c + 2], a3 = s[c + 3];
                s[c] = (byte)(Mul(a0, 14) ^ Mul(a1, 11) ^ Mul(a2, 13) ^ Mul(a3, 9));
                s[c + 1] = (byte)(Mul(a0, 9) ^ Mul(a1, 14) ^ Mul(a2, 11) ^ Mul(a3, 13));
                s[c + 2] = (byte)(Mul(a0, 13) ^ Mul(a1, 9) ^ Mul(a2, 14) ^ Mul(a3, 11));
                s[c + 3] = (byte)(Mul(a0, 11) ^ Mul(a1, 13) ^ Mul(a2, 9) ^ Mul(a3, 14));
            }
        }

        static byte Mul2(byte b)
        {
            return (byte)((b << 1) ^ ((b & 0x80) != 0 ? 0x1b : 0));
        }

        static byte Mul(byte a, byte b)
        {
            byte p = 0;
            for (int i = 0; i < 8; i++)
            {
                if ((b & 1) != 0) p ^= a;
                a = Mul2(a);
                b >>= 1;
            }
            return p;
        }
    }
}
