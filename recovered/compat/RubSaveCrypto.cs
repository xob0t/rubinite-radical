// Clean-room pure-C# AES-256-CBC + PKCS7 helper for Rubinite's ENC1: save format.
// Word-oriented T-table AES-256 (FIPS-197 + Equivalent Inverse Cipher) with pooled buffers
// and zero per-block or intermediate allocations.
// Zero System.Security.Cryptography dependency (for clean dn2cpp AOT on PC and PS Vita).
// Plaintext JSON inputs pass through unchanged on Decrypt, matching SaveCrypto.Decrypt.
//
// Copyright (c) 2026 xob0t (MIT License).

using System;
using System.Collections.Generic;
using System.IO;
using System.Text;
using System.Threading;

namespace RubCompat
{
    public static class RubSaveCrypto
    {
        public const string Header = "ENC1:";

        // Cap pooled buffer retention so a one-off giant input never pins memory permanently.
        const int MaxPooledBytes = 512 * 1024;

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
        static readonly uint[] Te0 = new uint[256];
        static readonly uint[] Te1 = new uint[256];
        static readonly uint[] Te2 = new uint[256];
        static readonly uint[] Te3 = new uint[256];
        static readonly uint[] Td0 = new uint[256];
        static readonly uint[] Td1 = new uint[256];
        static readonly uint[] Td2 = new uint[256];
        static readonly uint[] Td3 = new uint[256];
        static readonly sbyte[] B64Dec = new sbyte[128];

        static readonly uint[] DefaultEncKeys;
        static readonly uint[] DefaultDecKeys;

        static byte[] s_pooledBytes;

        // Per-path write coalescing cache for DataSaver.WriteEncrypted and DataSaver.AtomicWriteAllText.
        // Safe because every save-file write/delete in Rubinite funnels through DataSaver (which calls
        // InvalidatePath / InvalidateUnder on IO_WriteFile, IO_DeleteFile, IO_DeleteDir and AtomicWriteAllText),
        // no code inspects file mtimes, and every skip verifies File.Exists(path) (or an active async write)
        // before returning true.
        static readonly object s_cacheLock = new object();
        static readonly Dictionary<string, string> s_lastEncryptedPlain = new Dictionary<string, string>(StringComparer.Ordinal);
        static readonly Dictionary<string, string> s_lastRawText = new Dictionary<string, string>(StringComparer.Ordinal);
        static string s_lastLargePlain;
        // 2-slot ciphertext reuse cache so primary + backup writes of the same save snapshot
        // (GameData.json + Flags.json) run AES-256 + Base64 once instead of twice.
        static string s_recentPlain0, s_recentCipher0;
        static string s_recentPlain1, s_recentCipher1;
        static int s_recentSlot;

        // Serialized single background save worker (enabled on PS Vita via RubSaveHooks.Install; PC stays sync).
        struct PendingWrite
        {
            public string RawPath;
            public string PlainText;
            public string RawContent;
            public bool Encrypt;
            public long Gen;
        }

        static readonly object s_asyncLock = new object();
        // Atomic int flags/counters read via Interlocked.CompareExchange(ref x, 0, 0) / Interlocked.Exchange
        // for guaranteed full-barrier ordering on ARMv7 under dn2cpp.
        static int s_asyncEnabled;
        static int s_compactJson;
        static int s_pendingCount;
        static Thread s_workerThread;
        static readonly Queue<string> s_pendingOrder = new Queue<string>();
        static readonly Dictionary<string, PendingWrite> s_pendingByKey = new Dictionary<string, PendingWrite>(StringComparer.Ordinal);
        static readonly Dictionary<string, long> s_latestGenByKey = new Dictionary<string, long>(StringComparer.Ordinal);
        static long s_nextGen;
        static bool s_inFlight;
        static string s_inFlightKey;

        public static Action<string> OnAsyncWriteError;
        public static Action OnDirCacheInvalidated;

        public static int CoalescedEncryptedWrites;
        public static int CoalescedRawWrites;
        public static int ReusedCiphertexts;
        public static int AsyncEnqueuedWrites;
        public static int CoalescedQueuedWrites;
        public static int AsyncCompletedWrites;
        public static int AsyncFlushWaits;

        public static bool AsyncWrites { get { return Interlocked.CompareExchange(ref s_asyncEnabled, 0, 0) != 0; } }
        public static bool CompactJson { get { return Interlocked.CompareExchange(ref s_compactJson, 0, 0) != 0; } }

        static int ReadPendingCount()
        {
            return Interlocked.CompareExchange(ref s_pendingCount, 0, 0);
        }

        public static void SetAsyncWrites(bool enabled)
        {
            Interlocked.Exchange(ref s_asyncEnabled, enabled ? 1 : 0);
            if (!enabled) FlushAll();
        }

        public static void SetCompactJson(bool compact)
        {
            Interlocked.Exchange(ref s_compactJson, compact ? 1 : 0);
        }

        static RubSaveCrypto()
        {
            for (int i = 0; i < 256; i++)
            {
                byte s = SBox[i];
                InvSBox[s] = (byte)i;
                byte s2 = Mul2(s);
                byte s3 = (byte)(s2 ^ s);
                uint te = ((uint)s2 << 24) | ((uint)s << 16) | ((uint)s << 8) | (uint)s3;
                Te0[i] = te;
                Te1[i] = (te >> 8) | (te << 24);
                Te2[i] = (te >> 16) | (te << 16);
                Te3[i] = (te >> 24) | (te << 8);
            }

            for (int i = 0; i < 256; i++)
            {
                byte isb = InvSBox[i];
                byte s2 = Mul2(isb);
                byte s4 = Mul2(s2);
                byte s8 = Mul2(s4);
                byte s9 = (byte)(s8 ^ isb);
                byte s11 = (byte)(s9 ^ s2);
                byte s13 = (byte)(s8 ^ s4 ^ isb);
                byte s14 = (byte)(s8 ^ s4 ^ s2);
                uint td = ((uint)s14 << 24) | ((uint)s9 << 16) | ((uint)s13 << 8) | (uint)s11;
                Td0[i] = td;
                Td1[i] = (td >> 8) | (td << 24);
                Td2[i] = (td >> 16) | (td << 16);
                Td3[i] = (td >> 24) | (td << 8);
            }

            for (int i = 0; i < 128; i++) B64Dec[i] = -1;
            for (int i = 'A'; i <= 'Z'; i++) B64Dec[i] = (sbyte)(i - 'A');
            for (int i = 'a'; i <= 'z'; i++) B64Dec[i] = (sbyte)(i - 'a' + 26);
            for (int i = '0'; i <= '9'; i++) B64Dec[i] = (sbyte)(i - '0' + 52);
            B64Dec['+'] = 62;
            B64Dec['/'] = 63;

            DefaultEncKeys = ExpandEncKeys256(DefaultKey);
            DefaultDecKeys = MakeDecKeys256(DefaultEncKeys);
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

            int utf8Len = Encoding.UTF8.GetByteCount(plainText);
            int pad = 16 - (utf8Len & 15);
            int cipherLen = utf8Len + pad;
            int payloadLen = 16 + cipherLen;
            int b64Len = ((payloadLen + 2) / 3) * 4;
            int totalChars = 5 + b64Len;

            byte[] buf = RentBytes(payloadLen);
            char[] chars = new char[totalChars];
            try
            {
                Buffer.BlockCopy(iv, 0, buf, 0, 16);
                Encoding.UTF8.GetBytes(plainText, 0, plainText.Length, buf, 16);
                byte padByte = (byte)pad;
                int padStart = 16 + utf8Len;
                for (int i = padStart; i < payloadLen; i++) buf[i] = padByte;

                EncryptCbcInPlace(buf, 16, cipherLen, DefaultEncKeys, buf, 0);

                chars[0] = 'E';
                chars[1] = 'N';
                chars[2] = 'C';
                chars[3] = '1';
                chars[4] = ':';
                int written = Convert.ToBase64CharArray(buf, 0, payloadLen, chars, 5);
                return new string(chars, 0, 5 + written);
            }
            finally
            {
                ReturnBytes(buf);
            }
        }

        public static string Decrypt(string content)
        {
            if (string.IsNullOrEmpty(content) || !content.StartsWith(Header, StringComparison.Ordinal))
                return content;

            int srcLen = content.Length - 5;
            int maxDecoded = ((srcLen + 3) / 4) * 3;
            byte[] buf = RentBytes(maxDecoded < 32 ? 32 : maxDecoded);
            try
            {
                int payloadLen = DecodeBase64FromString(content, 5, buf);
                if (payloadLen < 32 || ((payloadLen - 16) & 15) != 0)
                    throw new FormatException("Invalid ENC1 payload length: " + payloadLen);

                int cipherLen = payloadLen - 16;
                DecryptCbcInPlace(buf, 16, cipherLen, DefaultDecKeys, buf, 0);

                int pad = buf[payloadLen - 1];
                if (pad < 1 || pad > 16) throw new FormatException("Invalid PKCS7 padding");
                int plainEnd = payloadLen - pad;
                for (int i = plainEnd; i < payloadLen; i++)
                    if (buf[i] != pad) throw new FormatException("Invalid PKCS7 padding byte");

                return Encoding.UTF8.GetString(buf, 16, cipherLen - pad);
            }
            finally
            {
                ReturnBytes(buf);
            }
        }

        // Low-level AES-256-CBC helpers (also usable directly for FIPS-197 / NIST SP 800-38A unit tests).
        public static byte[] EncryptCbc(byte[] plain, byte[] roundKeys, byte[] iv)
        {
            if (plain == null) throw new ArgumentNullException("plain");
            if (roundKeys == null || roundKeys.Length != 240) throw new ArgumentException("AES-256 round keys must be 240 bytes", "roundKeys");
            if (iv == null || iv.Length != 16) throw new ArgumentException("IV must be 16 bytes", "iv");

            int pad = 16 - (plain.Length & 15);
            int total = plain.Length + pad;
            byte[] output = new byte[total];
            Buffer.BlockCopy(plain, 0, output, 0, plain.Length);
            byte padByte = (byte)pad;
            for (int i = plain.Length; i < total; i++) output[i] = padByte;

            uint[] ek = BytesToWords(roundKeys);
            EncryptCbcInPlace(output, 0, total, ek, iv, 0);
            return output;
        }

        public static byte[] DecryptCbc(byte[] cipher, int offset, int length, byte[] roundKeys, byte[] iv)
        {
            if (cipher == null) throw new ArgumentNullException("cipher");
            if (roundKeys == null || roundKeys.Length != 240) throw new ArgumentException("AES-256 round keys must be 240 bytes", "roundKeys");
            if (iv == null || iv.Length != 16) throw new ArgumentException("IV must be 16 bytes", "iv");
            if (length <= 0 || (length & 15) != 0) throw new FormatException("Invalid ciphertext block length");

            byte[] output = new byte[length];
            Buffer.BlockCopy(cipher, offset, output, 0, length);

            uint[] dk = MakeDecKeys256(BytesToWords(roundKeys));
            DecryptCbcInPlace(output, 0, length, dk, iv, 0);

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
            uint[] ek = ExpandEncKeys256(key);
            byte[] rk = new byte[240];
            for (int i = 0; i < 60; i++)
            {
                uint w = ek[i];
                int o = i * 4;
                rk[o] = (byte)(w >> 24);
                rk[o + 1] = (byte)(w >> 16);
                rk[o + 2] = (byte)(w >> 8);
                rk[o + 3] = (byte)w;
            }
            return rk;
        }

        public static void EncryptBlock(byte[] s, byte[] rk)
        {
            if (s == null || s.Length < 16) throw new ArgumentException("Block must be at least 16 bytes", "s");
            if (rk == null || rk.Length != 240) throw new ArgumentException("AES-256 round keys must be 240 bytes", "rk");
            uint[] ek = BytesToWords(rk);
            EncryptBlockWords(s, 0, ek);
        }

        public static void DecryptBlock(byte[] s, byte[] rk)
        {
            if (s == null || s.Length < 16) throw new ArgumentException("Block must be at least 16 bytes", "s");
            if (rk == null || rk.Length != 240) throw new ArgumentException("AES-256 round keys must be 240 bytes", "rk");
            uint[] dk = MakeDecKeys256(BytesToWords(rk));
            DecryptBlockWords(s, 0, dk);
        }

        // ---------------------------------------------------------------- key schedule (word-oriented)

        static uint[] ExpandEncKeys256(byte[] key)
        {
            if (key == null || key.Length != 32) throw new ArgumentException("AES-256 key must be 32 bytes", "key");
            uint[] w = new uint[60]; // 15 round keys * 4 words
            for (int i = 0; i < 8; i++)
            {
                int o = i * 4;
                w[i] = ((uint)key[o] << 24) | ((uint)key[o + 1] << 16) | ((uint)key[o + 2] << 8) | (uint)key[o + 3];
            }
            byte[] sb = SBox;
            byte rcon = 1;
            for (int i = 8; i < 60; i++)
            {
                uint temp = w[i - 1];
                if ((i & 7) == 0)
                {
                    temp = ((uint)(sb[(temp >> 16) & 0xff] ^ rcon) << 24)
                         | ((uint)sb[(temp >> 8) & 0xff] << 16)
                         | ((uint)sb[temp & 0xff] << 8)
                         | (uint)sb[temp >> 24];
                    rcon = Mul2(rcon);
                }
                else if ((i & 7) == 4)
                {
                    temp = ((uint)sb[temp >> 24] << 24)
                         | ((uint)sb[(temp >> 16) & 0xff] << 16)
                         | ((uint)sb[(temp >> 8) & 0xff] << 8)
                         | (uint)sb[temp & 0xff];
                }
                w[i] = w[i - 8] ^ temp;
            }
            return w;
        }

        static uint[] MakeDecKeys256(uint[] ek)
        {
            uint[] dk = new uint[60];
            // Reverse round order: dk[0..3] = ek[56..59], dk[56..59] = ek[0..3].
            dk[0] = ek[56]; dk[1] = ek[57]; dk[2] = ek[58]; dk[3] = ek[59];
            dk[56] = ek[0]; dk[57] = ek[1]; dk[58] = ek[2]; dk[59] = ek[3];

            // Equivalent Inverse Cipher: apply InvMixColumns to intermediate round keys (rounds 1..13).
            byte[] sb = SBox;
            uint[] td0 = Td0, td1 = Td1, td2 = Td2, td3 = Td3;
            for (int r = 1; r <= 13; r++)
            {
                int src = (14 - r) * 4;
                int dst = r * 4;
                for (int j = 0; j < 4; j++)
                {
                    uint w = ek[src + j];
                    dk[dst + j] = td0[sb[w >> 24]]
                                ^ td1[sb[(w >> 16) & 0xff]]
                                ^ td2[sb[(w >> 8) & 0xff]]
                                ^ td3[sb[w & 0xff]];
                }
            }
            return dk;
        }

        static uint[] BytesToWords(byte[] rk)
        {
            uint[] w = new uint[60];
            for (int i = 0; i < 60; i++)
            {
                int o = i * 4;
                w[i] = ((uint)rk[o] << 24) | ((uint)rk[o + 1] << 16) | ((uint)rk[o + 2] << 8) | (uint)rk[o + 3];
            }
            return w;
        }

        // ---------------------------------------------------------------- T-table AES-256 core

        static void EncryptCbcInPlace(byte[] buf, int offset, int length, uint[] ek, byte[] iv, int ivOffset)
        {
            uint[] te0 = Te0, te1 = Te1, te2 = Te2, te3 = Te3;
            byte[] sb = SBox;

            uint c0 = ((uint)iv[ivOffset] << 24) | ((uint)iv[ivOffset + 1] << 16) | ((uint)iv[ivOffset + 2] << 8) | (uint)iv[ivOffset + 3];
            uint c1 = ((uint)iv[ivOffset + 4] << 24) | ((uint)iv[ivOffset + 5] << 16) | ((uint)iv[ivOffset + 6] << 8) | (uint)iv[ivOffset + 7];
            uint c2 = ((uint)iv[ivOffset + 8] << 24) | ((uint)iv[ivOffset + 9] << 16) | ((uint)iv[ivOffset + 10] << 8) | (uint)iv[ivOffset + 11];
            uint c3 = ((uint)iv[ivOffset + 12] << 24) | ((uint)iv[ivOffset + 13] << 16) | ((uint)iv[ivOffset + 14] << 8) | (uint)iv[ivOffset + 15];

            uint k0 = ek[0], k1 = ek[1], k2 = ek[2], k3 = ek[3];
            uint kf0 = ek[56], kf1 = ek[57], kf2 = ek[58], kf3 = ek[59];

            int end = offset + length;
            for (int off = offset; off < end; off += 16)
            {
                uint s0 = (((uint)buf[off] << 24) | ((uint)buf[off + 1] << 16) | ((uint)buf[off + 2] << 8) | (uint)buf[off + 3]) ^ c0 ^ k0;
                uint s1 = (((uint)buf[off + 4] << 24) | ((uint)buf[off + 5] << 16) | ((uint)buf[off + 6] << 8) | (uint)buf[off + 7]) ^ c1 ^ k1;
                uint s2 = (((uint)buf[off + 8] << 24) | ((uint)buf[off + 9] << 16) | ((uint)buf[off + 10] << 8) | (uint)buf[off + 11]) ^ c2 ^ k2;
                uint s3 = (((uint)buf[off + 12] << 24) | ((uint)buf[off + 13] << 16) | ((uint)buf[off + 14] << 8) | (uint)buf[off + 15]) ^ c3 ^ k3;

                uint t0, t1, t2, t3;
                // Rounds 1..12 (6 unrolled pairs)
                for (int r = 4; r < 52; r += 8)
                {
                    t0 = te0[s0 >> 24] ^ te1[(s1 >> 16) & 0xff] ^ te2[(s2 >> 8) & 0xff] ^ te3[s3 & 0xff] ^ ek[r];
                    t1 = te0[s1 >> 24] ^ te1[(s2 >> 16) & 0xff] ^ te2[(s3 >> 8) & 0xff] ^ te3[s0 & 0xff] ^ ek[r + 1];
                    t2 = te0[s2 >> 24] ^ te1[(s3 >> 16) & 0xff] ^ te2[(s0 >> 8) & 0xff] ^ te3[s1 & 0xff] ^ ek[r + 2];
                    t3 = te0[s3 >> 24] ^ te1[(s0 >> 16) & 0xff] ^ te2[(s1 >> 8) & 0xff] ^ te3[s2 & 0xff] ^ ek[r + 3];

                    s0 = te0[t0 >> 24] ^ te1[(t1 >> 16) & 0xff] ^ te2[(t2 >> 8) & 0xff] ^ te3[t3 & 0xff] ^ ek[r + 4];
                    s1 = te0[t1 >> 24] ^ te1[(t2 >> 16) & 0xff] ^ te2[(t3 >> 8) & 0xff] ^ te3[t0 & 0xff] ^ ek[r + 5];
                    s2 = te0[t2 >> 24] ^ te1[(t3 >> 16) & 0xff] ^ te2[(t0 >> 8) & 0xff] ^ te3[t1 & 0xff] ^ ek[r + 6];
                    s3 = te0[t3 >> 24] ^ te1[(t0 >> 16) & 0xff] ^ te2[(t1 >> 8) & 0xff] ^ te3[t2 & 0xff] ^ ek[r + 7];
                }

                // Round 13
                t0 = te0[s0 >> 24] ^ te1[(s1 >> 16) & 0xff] ^ te2[(s2 >> 8) & 0xff] ^ te3[s3 & 0xff] ^ ek[52];
                t1 = te0[s1 >> 24] ^ te1[(s2 >> 16) & 0xff] ^ te2[(s3 >> 8) & 0xff] ^ te3[s0 & 0xff] ^ ek[53];
                t2 = te0[s2 >> 24] ^ te1[(s3 >> 16) & 0xff] ^ te2[(s0 >> 8) & 0xff] ^ te3[s1 & 0xff] ^ ek[54];
                t3 = te0[s3 >> 24] ^ te1[(s0 >> 16) & 0xff] ^ te2[(s1 >> 8) & 0xff] ^ te3[s2 & 0xff] ^ ek[55];

                // Round 14 (final, no MixColumns)
                c0 = (((uint)sb[t0 >> 24] << 24) | ((uint)sb[(t1 >> 16) & 0xff] << 16) | ((uint)sb[(t2 >> 8) & 0xff] << 8) | (uint)sb[t3 & 0xff]) ^ kf0;
                c1 = (((uint)sb[t1 >> 24] << 24) | ((uint)sb[(t2 >> 16) & 0xff] << 16) | ((uint)sb[(t3 >> 8) & 0xff] << 8) | (uint)sb[t0 & 0xff]) ^ kf1;
                c2 = (((uint)sb[t2 >> 24] << 24) | ((uint)sb[(t3 >> 16) & 0xff] << 16) | ((uint)sb[(t0 >> 8) & 0xff] << 8) | (uint)sb[t1 & 0xff]) ^ kf2;
                c3 = (((uint)sb[t3 >> 24] << 24) | ((uint)sb[(t0 >> 16) & 0xff] << 16) | ((uint)sb[(t1 >> 8) & 0xff] << 8) | (uint)sb[t2 & 0xff]) ^ kf3;

                buf[off] = (byte)(c0 >> 24); buf[off + 1] = (byte)(c0 >> 16); buf[off + 2] = (byte)(c0 >> 8); buf[off + 3] = (byte)c0;
                buf[off + 4] = (byte)(c1 >> 24); buf[off + 5] = (byte)(c1 >> 16); buf[off + 6] = (byte)(c1 >> 8); buf[off + 7] = (byte)c1;
                buf[off + 8] = (byte)(c2 >> 24); buf[off + 9] = (byte)(c2 >> 16); buf[off + 10] = (byte)(c2 >> 8); buf[off + 11] = (byte)c2;
                buf[off + 12] = (byte)(c3 >> 24); buf[off + 13] = (byte)(c3 >> 16); buf[off + 14] = (byte)(c3 >> 8); buf[off + 15] = (byte)c3;
            }
        }

        static void DecryptCbcInPlace(byte[] buf, int offset, int length, uint[] dk, byte[] iv, int ivOffset)
        {
            uint[] td0 = Td0, td1 = Td1, td2 = Td2, td3 = Td3;
            byte[] isb = InvSBox;

            uint c0 = ((uint)iv[ivOffset] << 24) | ((uint)iv[ivOffset + 1] << 16) | ((uint)iv[ivOffset + 2] << 8) | (uint)iv[ivOffset + 3];
            uint c1 = ((uint)iv[ivOffset + 4] << 24) | ((uint)iv[ivOffset + 5] << 16) | ((uint)iv[ivOffset + 6] << 8) | (uint)iv[ivOffset + 7];
            uint c2 = ((uint)iv[ivOffset + 8] << 24) | ((uint)iv[ivOffset + 9] << 16) | ((uint)iv[ivOffset + 10] << 8) | (uint)iv[ivOffset + 11];
            uint c3 = ((uint)iv[ivOffset + 12] << 24) | ((uint)iv[ivOffset + 13] << 16) | ((uint)iv[ivOffset + 14] << 8) | (uint)iv[ivOffset + 15];

            uint k0 = dk[0], k1 = dk[1], k2 = dk[2], k3 = dk[3];
            uint kf0 = dk[56], kf1 = dk[57], kf2 = dk[58], kf3 = dk[59];

            int end = offset + length;
            for (int off = offset; off < end; off += 16)
            {
                uint in0 = ((uint)buf[off] << 24) | ((uint)buf[off + 1] << 16) | ((uint)buf[off + 2] << 8) | (uint)buf[off + 3];
                uint in1 = ((uint)buf[off + 4] << 24) | ((uint)buf[off + 5] << 16) | ((uint)buf[off + 6] << 8) | (uint)buf[off + 7];
                uint in2 = ((uint)buf[off + 8] << 24) | ((uint)buf[off + 9] << 16) | ((uint)buf[off + 10] << 8) | (uint)buf[off + 11];
                uint in3 = ((uint)buf[off + 12] << 24) | ((uint)buf[off + 13] << 16) | ((uint)buf[off + 14] << 8) | (uint)buf[off + 15];

                uint s0 = in0 ^ k0;
                uint s1 = in1 ^ k1;
                uint s2 = in2 ^ k2;
                uint s3 = in3 ^ k3;

                uint t0, t1, t2, t3;
                // Rounds 1..12 (6 unrolled pairs)
                for (int r = 4; r < 52; r += 8)
                {
                    t0 = td0[s0 >> 24] ^ td1[(s3 >> 16) & 0xff] ^ td2[(s2 >> 8) & 0xff] ^ td3[s1 & 0xff] ^ dk[r];
                    t1 = td0[s1 >> 24] ^ td1[(s0 >> 16) & 0xff] ^ td2[(s3 >> 8) & 0xff] ^ td3[s2 & 0xff] ^ dk[r + 1];
                    t2 = td0[s2 >> 24] ^ td1[(s1 >> 16) & 0xff] ^ td2[(s0 >> 8) & 0xff] ^ td3[s3 & 0xff] ^ dk[r + 2];
                    t3 = td0[s3 >> 24] ^ td1[(s2 >> 16) & 0xff] ^ td2[(s1 >> 8) & 0xff] ^ td3[s0 & 0xff] ^ dk[r + 3];

                    s0 = td0[t0 >> 24] ^ td1[(t3 >> 16) & 0xff] ^ td2[(t2 >> 8) & 0xff] ^ td3[t1 & 0xff] ^ dk[r + 4];
                    s1 = td0[t1 >> 24] ^ td1[(t0 >> 16) & 0xff] ^ td2[(t3 >> 8) & 0xff] ^ td3[t2 & 0xff] ^ dk[r + 5];
                    s2 = td0[t2 >> 24] ^ td1[(t1 >> 16) & 0xff] ^ td2[(t0 >> 8) & 0xff] ^ td3[t3 & 0xff] ^ dk[r + 6];
                    s3 = td0[t3 >> 24] ^ td1[(t2 >> 16) & 0xff] ^ td2[(t1 >> 8) & 0xff] ^ td3[t0 & 0xff] ^ dk[r + 7];
                }

                // Round 13
                t0 = td0[s0 >> 24] ^ td1[(s3 >> 16) & 0xff] ^ td2[(s2 >> 8) & 0xff] ^ td3[s1 & 0xff] ^ dk[52];
                t1 = td0[s1 >> 24] ^ td1[(s0 >> 16) & 0xff] ^ td2[(s3 >> 8) & 0xff] ^ td3[s2 & 0xff] ^ dk[53];
                t2 = td0[s2 >> 24] ^ td1[(s1 >> 16) & 0xff] ^ td2[(s0 >> 8) & 0xff] ^ td3[s3 & 0xff] ^ dk[54];
                t3 = td0[s3 >> 24] ^ td1[(s2 >> 16) & 0xff] ^ td2[(s1 >> 8) & 0xff] ^ td3[s0 & 0xff] ^ dk[55];

                // Round 14 (final, no InvMixColumns) + CBC XOR with previous ciphertext block
                uint p0 = (((uint)isb[t0 >> 24] << 24) | ((uint)isb[(t3 >> 16) & 0xff] << 16) | ((uint)isb[(t2 >> 8) & 0xff] << 8) | (uint)isb[t1 & 0xff]) ^ kf0 ^ c0;
                uint p1 = (((uint)isb[t1 >> 24] << 24) | ((uint)isb[(t0 >> 16) & 0xff] << 16) | ((uint)isb[(t3 >> 8) & 0xff] << 8) | (uint)isb[t2 & 0xff]) ^ kf1 ^ c1;
                uint p2 = (((uint)isb[t2 >> 24] << 24) | ((uint)isb[(t1 >> 16) & 0xff] << 16) | ((uint)isb[(t0 >> 8) & 0xff] << 8) | (uint)isb[t3 & 0xff]) ^ kf2 ^ c2;
                uint p3 = (((uint)isb[t3 >> 24] << 24) | ((uint)isb[(t2 >> 16) & 0xff] << 16) | ((uint)isb[(t1 >> 8) & 0xff] << 8) | (uint)isb[t0 & 0xff]) ^ kf3 ^ c3;

                c0 = in0; c1 = in1; c2 = in2; c3 = in3;

                buf[off] = (byte)(p0 >> 24); buf[off + 1] = (byte)(p0 >> 16); buf[off + 2] = (byte)(p0 >> 8); buf[off + 3] = (byte)p0;
                buf[off + 4] = (byte)(p1 >> 24); buf[off + 5] = (byte)(p1 >> 16); buf[off + 6] = (byte)(p1 >> 8); buf[off + 7] = (byte)p1;
                buf[off + 8] = (byte)(p2 >> 24); buf[off + 9] = (byte)(p2 >> 16); buf[off + 10] = (byte)(p2 >> 8); buf[off + 11] = (byte)p2;
                buf[off + 12] = (byte)(p3 >> 24); buf[off + 13] = (byte)(p3 >> 16); buf[off + 14] = (byte)(p3 >> 8); buf[off + 15] = (byte)p3;
            }
        }

        static void EncryptBlockWords(byte[] buf, int off, uint[] ek)
        {
            uint[] te0 = Te0, te1 = Te1, te2 = Te2, te3 = Te3;
            byte[] sb = SBox;

            uint s0 = (((uint)buf[off] << 24) | ((uint)buf[off + 1] << 16) | ((uint)buf[off + 2] << 8) | (uint)buf[off + 3]) ^ ek[0];
            uint s1 = (((uint)buf[off + 4] << 24) | ((uint)buf[off + 5] << 16) | ((uint)buf[off + 6] << 8) | (uint)buf[off + 7]) ^ ek[1];
            uint s2 = (((uint)buf[off + 8] << 24) | ((uint)buf[off + 9] << 16) | ((uint)buf[off + 10] << 8) | (uint)buf[off + 11]) ^ ek[2];
            uint s3 = (((uint)buf[off + 12] << 24) | ((uint)buf[off + 13] << 16) | ((uint)buf[off + 14] << 8) | (uint)buf[off + 15]) ^ ek[3];

            uint t0, t1, t2, t3;
            for (int r = 4; r < 52; r += 8)
            {
                t0 = te0[s0 >> 24] ^ te1[(s1 >> 16) & 0xff] ^ te2[(s2 >> 8) & 0xff] ^ te3[s3 & 0xff] ^ ek[r];
                t1 = te0[s1 >> 24] ^ te1[(s2 >> 16) & 0xff] ^ te2[(s3 >> 8) & 0xff] ^ te3[s0 & 0xff] ^ ek[r + 1];
                t2 = te0[s2 >> 24] ^ te1[(s3 >> 16) & 0xff] ^ te2[(s0 >> 8) & 0xff] ^ te3[s1 & 0xff] ^ ek[r + 2];
                t3 = te0[s3 >> 24] ^ te1[(s0 >> 16) & 0xff] ^ te2[(s1 >> 8) & 0xff] ^ te3[s2 & 0xff] ^ ek[r + 3];

                s0 = te0[t0 >> 24] ^ te1[(t1 >> 16) & 0xff] ^ te2[(t2 >> 8) & 0xff] ^ te3[t3 & 0xff] ^ ek[r + 4];
                s1 = te0[t1 >> 24] ^ te1[(t2 >> 16) & 0xff] ^ te2[(t3 >> 8) & 0xff] ^ te3[t0 & 0xff] ^ ek[r + 5];
                s2 = te0[t2 >> 24] ^ te1[(t3 >> 16) & 0xff] ^ te2[(t0 >> 8) & 0xff] ^ te3[t1 & 0xff] ^ ek[r + 6];
                s3 = te0[t3 >> 24] ^ te1[(t0 >> 16) & 0xff] ^ te2[(t1 >> 8) & 0xff] ^ te3[t2 & 0xff] ^ ek[r + 7];
            }

            t0 = te0[s0 >> 24] ^ te1[(s1 >> 16) & 0xff] ^ te2[(s2 >> 8) & 0xff] ^ te3[s3 & 0xff] ^ ek[52];
            t1 = te0[s1 >> 24] ^ te1[(s2 >> 16) & 0xff] ^ te2[(s3 >> 8) & 0xff] ^ te3[s0 & 0xff] ^ ek[53];
            t2 = te0[s2 >> 24] ^ te1[(s3 >> 16) & 0xff] ^ te2[(s0 >> 8) & 0xff] ^ te3[s1 & 0xff] ^ ek[54];
            t3 = te0[s3 >> 24] ^ te1[(s0 >> 16) & 0xff] ^ te2[(s1 >> 8) & 0xff] ^ te3[s2 & 0xff] ^ ek[55];

            s0 = (((uint)sb[t0 >> 24] << 24) | ((uint)sb[(t1 >> 16) & 0xff] << 16) | ((uint)sb[(t2 >> 8) & 0xff] << 8) | (uint)sb[t3 & 0xff]) ^ ek[56];
            s1 = (((uint)sb[t1 >> 24] << 24) | ((uint)sb[(t2 >> 16) & 0xff] << 16) | ((uint)sb[(t3 >> 8) & 0xff] << 8) | (uint)sb[t0 & 0xff]) ^ ek[57];
            s2 = (((uint)sb[t2 >> 24] << 24) | ((uint)sb[(t3 >> 16) & 0xff] << 16) | ((uint)sb[(t0 >> 8) & 0xff] << 8) | (uint)sb[t1 & 0xff]) ^ ek[58];
            s3 = (((uint)sb[t3 >> 24] << 24) | ((uint)sb[(t0 >> 16) & 0xff] << 16) | ((uint)sb[(t1 >> 8) & 0xff] << 8) | (uint)sb[t2 & 0xff]) ^ ek[59];

            buf[off] = (byte)(s0 >> 24); buf[off + 1] = (byte)(s0 >> 16); buf[off + 2] = (byte)(s0 >> 8); buf[off + 3] = (byte)s0;
            buf[off + 4] = (byte)(s1 >> 24); buf[off + 5] = (byte)(s1 >> 16); buf[off + 6] = (byte)(s1 >> 8); buf[off + 7] = (byte)s1;
            buf[off + 8] = (byte)(s2 >> 24); buf[off + 9] = (byte)(s2 >> 16); buf[off + 10] = (byte)(s2 >> 8); buf[off + 11] = (byte)s2;
            buf[off + 12] = (byte)(s3 >> 24); buf[off + 13] = (byte)(s3 >> 16); buf[off + 14] = (byte)(s3 >> 8); buf[off + 15] = (byte)s3;
        }

        static void DecryptBlockWords(byte[] buf, int off, uint[] dk)
        {
            uint[] td0 = Td0, td1 = Td1, td2 = Td2, td3 = Td3;
            byte[] isb = InvSBox;

            uint s0 = (((uint)buf[off] << 24) | ((uint)buf[off + 1] << 16) | ((uint)buf[off + 2] << 8) | (uint)buf[off + 3]) ^ dk[0];
            uint s1 = (((uint)buf[off + 4] << 24) | ((uint)buf[off + 5] << 16) | ((uint)buf[off + 6] << 8) | (uint)buf[off + 7]) ^ dk[1];
            uint s2 = (((uint)buf[off + 8] << 24) | ((uint)buf[off + 9] << 16) | ((uint)buf[off + 10] << 8) | (uint)buf[off + 11]) ^ dk[2];
            uint s3 = (((uint)buf[off + 12] << 24) | ((uint)buf[off + 13] << 16) | ((uint)buf[off + 14] << 8) | (uint)buf[off + 15]) ^ dk[3];

            uint t0, t1, t2, t3;
            for (int r = 4; r < 52; r += 8)
            {
                t0 = td0[s0 >> 24] ^ td1[(s3 >> 16) & 0xff] ^ td2[(s2 >> 8) & 0xff] ^ td3[s1 & 0xff] ^ dk[r];
                t1 = td0[s1 >> 24] ^ td1[(s0 >> 16) & 0xff] ^ td2[(s3 >> 8) & 0xff] ^ td3[s2 & 0xff] ^ dk[r + 1];
                t2 = td0[s2 >> 24] ^ td1[(s1 >> 16) & 0xff] ^ td2[(s0 >> 8) & 0xff] ^ td3[s3 & 0xff] ^ dk[r + 2];
                t3 = td0[s3 >> 24] ^ td1[(s2 >> 16) & 0xff] ^ td2[(s1 >> 8) & 0xff] ^ td3[s0 & 0xff] ^ dk[r + 3];

                s0 = td0[t0 >> 24] ^ td1[(t3 >> 16) & 0xff] ^ td2[(t2 >> 8) & 0xff] ^ td3[t1 & 0xff] ^ dk[r + 4];
                s1 = td0[t1 >> 24] ^ td1[(t0 >> 16) & 0xff] ^ td2[(t3 >> 8) & 0xff] ^ td3[t2 & 0xff] ^ dk[r + 5];
                s2 = td0[t2 >> 24] ^ td1[(t1 >> 16) & 0xff] ^ td2[(t0 >> 8) & 0xff] ^ td3[t3 & 0xff] ^ dk[r + 6];
                s3 = td0[t3 >> 24] ^ td1[(t2 >> 16) & 0xff] ^ td2[(t1 >> 8) & 0xff] ^ td3[t0 & 0xff] ^ dk[r + 7];
            }

            t0 = td0[s0 >> 24] ^ td1[(s3 >> 16) & 0xff] ^ td2[(s2 >> 8) & 0xff] ^ td3[s1 & 0xff] ^ dk[52];
            t1 = td0[s1 >> 24] ^ td1[(s0 >> 16) & 0xff] ^ td2[(s3 >> 8) & 0xff] ^ td3[s2 & 0xff] ^ dk[53];
            t2 = td0[s2 >> 24] ^ td1[(s1 >> 16) & 0xff] ^ td2[(s0 >> 8) & 0xff] ^ td3[s3 & 0xff] ^ dk[54];
            t3 = td0[s3 >> 24] ^ td1[(s2 >> 16) & 0xff] ^ td2[(s1 >> 8) & 0xff] ^ td3[s0 & 0xff] ^ dk[55];

            s0 = (((uint)isb[t0 >> 24] << 24) | ((uint)isb[(t3 >> 16) & 0xff] << 16) | ((uint)isb[(t2 >> 8) & 0xff] << 8) | (uint)isb[t1 & 0xff]) ^ dk[56];
            s1 = (((uint)isb[t1 >> 24] << 24) | ((uint)isb[(t0 >> 16) & 0xff] << 16) | ((uint)isb[(t3 >> 8) & 0xff] << 8) | (uint)isb[t2 & 0xff]) ^ dk[57];
            s2 = (((uint)isb[t2 >> 24] << 24) | ((uint)isb[(t1 >> 16) & 0xff] << 16) | ((uint)isb[(t0 >> 8) & 0xff] << 8) | (uint)isb[t3 & 0xff]) ^ dk[58];
            s3 = (((uint)isb[t3 >> 24] << 24) | ((uint)isb[(t2 >> 16) & 0xff] << 16) | ((uint)isb[(t1 >> 8) & 0xff] << 8) | (uint)isb[t0 & 0xff]) ^ dk[59];

            buf[off] = (byte)(s0 >> 24); buf[off + 1] = (byte)(s0 >> 16); buf[off + 2] = (byte)(s0 >> 8); buf[off + 3] = (byte)s0;
            buf[off + 4] = (byte)(s1 >> 24); buf[off + 5] = (byte)(s1 >> 16); buf[off + 6] = (byte)(s1 >> 8); buf[off + 7] = (byte)s1;
            buf[off + 8] = (byte)(s2 >> 24); buf[off + 9] = (byte)(s2 >> 16); buf[off + 10] = (byte)(s2 >> 8); buf[off + 11] = (byte)s2;
            buf[off + 12] = (byte)(s3 >> 24); buf[off + 13] = (byte)(s3 >> 16); buf[off + 14] = (byte)(s3 >> 8); buf[off + 15] = (byte)s3;
        }

        // ---------------------------------------------------------------- Base64 decode into pooled buffer

        // Decodes Base64 directly from s[start..s.Length) into dst without allocating a Substring or byte[].
        // Skips ASCII whitespace and enforces RFC 4648 / .NET Convert.FromBase64String padding rules.
        static int DecodeBase64FromString(string s, int start, byte[] dst)
        {
            sbyte[] dec = B64Dec;
            int len = s.Length;
            int outPos = 0;
            int q0 = 0, q1 = 0, q2 = 0, q3 = 0;
            int qCount = 0;
            int padCount = 0;
            bool ended = false;

            for (int i = start; i < len; i++)
            {
                char c = s[i];
                if (c == ' ' || c == '\t' || c == '\r' || c == '\n') continue;
                if (ended) throw new FormatException("Invalid Base64 character after padding");

                if (c == '=')
                {
                    if (qCount < 2) throw new FormatException("Invalid Base64 padding position");
                    padCount++;
                    qCount++;
                    if (qCount == 4)
                    {
                        if (padCount == 1)
                        {
                            dst[outPos++] = (byte)((q0 << 2) | (q1 >> 4));
                            dst[outPos++] = (byte)((q1 << 4) | (q2 >> 2));
                        }
                        else // padCount == 2
                        {
                            dst[outPos++] = (byte)((q0 << 2) | (q1 >> 4));
                        }
                        qCount = 0;
                        ended = true;
                    }
                    continue;
                }

                if (padCount != 0) throw new FormatException("Invalid Base64 data after '='");
                if (c >= 128) throw new FormatException("Invalid Base64 character");
                int v = dec[c];
                if (v < 0) throw new FormatException("Invalid Base64 character");

                if (qCount == 0) { q0 = v; qCount = 1; }
                else if (qCount == 1) { q1 = v; qCount = 2; }
                else if (qCount == 2) { q2 = v; qCount = 3; }
                else
                {
                    q3 = v;
                    dst[outPos++] = (byte)((q0 << 2) | (q1 >> 4));
                    dst[outPos++] = (byte)((q1 << 4) | (q2 >> 2));
                    dst[outPos++] = (byte)((q2 << 6) | q3);
                    qCount = 0;
                }
            }

            if (qCount != 0) throw new FormatException("Truncated Base64 input");
            return outPos;
        }

        // ---------------------------------------------------------------- ciphertext reuse & serialized save writes

        public static string EncryptOrReuse(string plainText)
        {
            if (string.IsNullOrEmpty(plainText)) return plainText;
            lock (s_cacheLock)
            {
                if (s_recentCipher0 != null &&
                    (ReferenceEquals(s_recentPlain0, plainText) || string.Equals(s_recentPlain0, plainText, StringComparison.Ordinal)))
                {
                    Interlocked.Increment(ref ReusedCiphertexts);
                    return s_recentCipher0;
                }
                if (s_recentCipher1 != null &&
                    (ReferenceEquals(s_recentPlain1, plainText) || string.Equals(s_recentPlain1, plainText, StringComparison.Ordinal)))
                {
                    Interlocked.Increment(ref ReusedCiphertexts);
                    return s_recentCipher1;
                }
            }
            string cipher = Encrypt(plainText);
            lock (s_cacheLock)
            {
                if (s_recentSlot == 0)
                {
                    s_recentPlain0 = plainText;
                    s_recentCipher0 = cipher;
                    s_recentSlot = 1;
                }
                else
                {
                    s_recentPlain1 = plainText;
                    s_recentCipher1 = cipher;
                    s_recentSlot = 0;
                }
            }
            return cipher;
        }

        public static void WriteEncrypted(string path, string plainText)
        {
            if (TrySkipEncryptedWrite(path, plainText)) return;
            WriteEncryptedNoSkip(path, plainText);
        }

        public static void WriteEncryptedNoSkip(string path, string plainText)
        {
            if (string.IsNullOrEmpty(path)) return;
            if (AsyncWrites)
            {
                EnqueueAsyncWrite(path, plainText, null, true);
                return;
            }
            string cipher = EncryptOrReuse(plainText);
            AtomicWriteToDisk(path, cipher);
            RecordEncryptedWrite(path, plainText);
        }

        public static void WriteRaw(string path, string content)
        {
            if (TrySkipRawWrite(path, content)) return;
            WriteRawNoSkip(path, content);
        }

        public static void WriteRawNoSkip(string path, string content)
        {
            if (string.IsNullOrEmpty(path)) return;
            if (AsyncWrites)
            {
                EnqueueAsyncWrite(path, null, content, false);
                return;
            }
            AtomicWriteToDisk(path, content);
            RecordRawWrite(path, content);
        }

        public static void AtomicWriteToDisk(string path, string content)
        {
            string dir = System.IO.Path.GetDirectoryName(path);
            if (!string.IsNullOrEmpty(dir) && !Directory.Exists(dir))
                Directory.CreateDirectory(dir);
            string tmp = path + ".tmp";
            File.WriteAllText(tmp, content);
            if (!File.Exists(path))
            {
                File.Move(tmp, path);
                return;
            }
            for (int attempt = 0; ; attempt++)
            {
                try
                {
                    File.Replace(tmp, path, null, true);
                    return;
                }
                catch
                {
                    if (attempt < 5)
                    {
                        Thread.Sleep(40);
                    }
                    else
                    {
                        File.Delete(path);
                        File.Move(tmp, path);
                        return;
                    }
                }
            }
        }

        // Strict lock hierarchy throughout: s_asyncLock -> s_cacheLock (never reverse).
        static void EnqueueAsyncWrite(string path, string plainText, string rawContent, bool encrypt)
        {
            string key = NormalizePathKey(path);
            lock (s_asyncLock)
            {
                long gen = ++s_nextGen;
                var item = new PendingWrite
                {
                    RawPath = path,
                    PlainText = plainText,
                    RawContent = rawContent,
                    Encrypt = encrypt,
                    Gen = gen,
                };
                s_latestGenByKey[key] = gen;
                if (s_pendingByKey.ContainsKey(key))
                {
                    s_pendingByKey[key] = item;
                    Interlocked.Increment(ref CoalescedQueuedWrites);
                }
                else
                {
                    s_pendingByKey[key] = item;
                    s_pendingOrder.Enqueue(key);
                }
                // Update write-coalescing cache atomically with queue & generation under s_asyncLock -> s_cacheLock.
                lock (s_cacheLock)
                {
                    if (encrypt)
                        RecordEncryptedWriteKeyLocked(key, plainText);
                    else if (rawContent == null || !rawContent.StartsWith(Header, StringComparison.Ordinal))
                        RecordRawWriteKeyLocked(key, rawContent);
                }
                Interlocked.Exchange(ref s_pendingCount, s_pendingOrder.Count + (s_inFlight ? 1 : 0));
                Interlocked.Increment(ref AsyncEnqueuedWrites);
                if (s_workerThread == null)
                {
                    s_workerThread = new Thread(SaveWorkerLoop);
                    s_workerThread.IsBackground = true;
                    s_workerThread.Name = "RubSaveWorker";
                    s_workerThread.Start();
                }
                Monitor.PulseAll(s_asyncLock);
            }
        }

        static void SaveWorkerLoop()
        {
            while (true)
            {
                string key;
                PendingWrite item;
                lock (s_asyncLock)
                {
                    while (s_pendingOrder.Count == 0)
                        Monitor.Wait(s_asyncLock);
                    key = s_pendingOrder.Dequeue();
                    item = s_pendingByKey[key];
                    s_pendingByKey.Remove(key);
                    s_inFlight = true;
                    s_inFlightKey = key;
                    Interlocked.Exchange(ref s_pendingCount, s_pendingOrder.Count + 1);
                }

                bool failed = false;
                string errMsg = null;
                try
                {
                    string payload = item.Encrypt ? EncryptOrReuse(item.PlainText) : item.RawContent;
                    AtomicWriteToDisk(item.RawPath, payload);
                    Interlocked.Increment(ref AsyncCompletedWrites);
                }
                catch (Exception ex)
                {
                    failed = true;
                    errMsg = "[RubSaveCrypto] async save failed for " + item.RawPath + ": " + ex;
                }

                lock (s_asyncLock)
                {
                    // Invalidate stale cache entry BEFORE clearing s_inFlight / pulsing Flush waiters
                    // so a thread waking from FlushPath/FlushAll can never skip an immediate retry.
                    if (failed)
                    {
                        long latest;
                        if (!s_latestGenByKey.TryGetValue(key, out latest) || latest == item.Gen)
                        {
                            lock (s_cacheLock)
                            {
                                InvalidatePathKeyLocked(key);
                            }
                        }
                    }
                    s_inFlight = false;
                    s_inFlightKey = null;
                    Interlocked.Exchange(ref s_pendingCount, s_pendingOrder.Count);
                    Monitor.PulseAll(s_asyncLock);
                }

                if (errMsg != null)
                    NotifyAsyncWriteError(errMsg);
            }
        }

        static void NotifyAsyncWriteError(string errMsg)
        {
            Action<string> cb = OnAsyncWriteError;
            if (cb != null)
            {
                try { cb(errMsg); }
                catch { }
            }
        }

        static bool IsPendingOrInFlightKeyLocked(string key)
        {
            return s_pendingByKey.ContainsKey(key) ||
                   (s_inFlight && string.Equals(s_inFlightKey, key, StringComparison.Ordinal));
        }

        static bool HasPendingOrInFlightUnderKey(string normPrefix)
        {
            if (s_inFlight && PathIsUnder(s_inFlightKey, normPrefix)) return true;
            foreach (string k in s_pendingByKey.Keys)
            {
                if (PathIsUnder(k, normPrefix)) return true;
            }
            return false;
        }

        public static void FlushPath(string path)
        {
            if (ReadPendingCount() == 0 || string.IsNullOrEmpty(path)) return;
            string key = NormalizePathKey(path);
            bool waited = false;
            lock (s_asyncLock)
            {
                while (IsPendingOrInFlightKeyLocked(key))
                {
                    waited = true;
                    Monitor.Wait(s_asyncLock);
                }
            }
            if (waited) Interlocked.Increment(ref AsyncFlushWaits);
        }

        public static void FlushUnder(string prefix)
        {
            if (ReadPendingCount() == 0 || string.IsNullOrEmpty(prefix)) return;
            string norm = NormalizePathKey(prefix);
            bool waited = false;
            lock (s_asyncLock)
            {
                while (HasPendingOrInFlightUnderKey(norm))
                {
                    waited = true;
                    Monitor.Wait(s_asyncLock);
                }
            }
            if (waited) Interlocked.Increment(ref AsyncFlushWaits);
        }

        public static void FlushAll()
        {
            if (ReadPendingCount() == 0) return;
            bool waited = false;
            lock (s_asyncLock)
            {
                while (s_pendingOrder.Count > 0 || s_inFlight)
                {
                    waited = true;
                    Monitor.Wait(s_asyncLock);
                }
            }
            if (waited) Interlocked.Increment(ref AsyncFlushWaits);
        }

        static string NormalizePathKey(string path)
        {
            if (string.IsNullOrEmpty(path)) return "";
            string s = path.IndexOf('\\') >= 0 ? path.Replace('\\', '/') : path;
            if (s.IndexOf("//", StringComparison.Ordinal) >= 0)
            {
                var sb = new StringBuilder(s.Length);
                bool prevSlash = false;
                for (int i = 0; i < s.Length; i++)
                {
                    char c = s[i];
                    if (c == '/')
                    {
                        if (!prevSlash) sb.Append(c);
                        prevSlash = true;
                    }
                    else
                    {
                        sb.Append(c);
                        prevSlash = false;
                    }
                }
                s = sb.ToString();
            }
            int end = s.Length;
            while (end > 1 && s[end - 1] == '/') end--;
            return end == s.Length ? s : s.Substring(0, end);
        }

        static bool PathIsUnder(string key, string normPrefix)
        {
            if (string.IsNullOrEmpty(key) || string.IsNullOrEmpty(normPrefix)) return false;
            if (string.Equals(key, normPrefix, StringComparison.Ordinal)) return true;
            return key.Length > normPrefix.Length &&
                   key[normPrefix.Length] == '/' &&
                   key.StartsWith(normPrefix, StringComparison.Ordinal);
        }

        // ---------------------------------------------------------------- per-path write coalescing

        static void RecordEncryptedWriteKeyLocked(string key, string plainText)
        {
            string stored = plainText;
            if (plainText != null)
            {
                // Share a single string instance when primary and backup saves write identical large JSON.
                if (string.Equals(s_lastLargePlain, plainText, StringComparison.Ordinal))
                    stored = s_lastLargePlain;
                else if (plainText.Length >= 1024)
                    s_lastLargePlain = plainText;
            }
            s_lastEncryptedPlain[key] = stored;
            s_lastRawText.Remove(key);
        }

        static void RecordRawWriteKeyLocked(string key, string content)
        {
            s_lastRawText[key] = content;
            s_lastEncryptedPlain.Remove(key);
        }

        static void InvalidatePathKeyLocked(string key)
        {
            string removed;
            if (s_lastEncryptedPlain.TryGetValue(key, out removed))
            {
                s_lastEncryptedPlain.Remove(key);
                if (ReferenceEquals(removed, s_lastLargePlain))
                    s_lastLargePlain = null;
            }
            s_lastRawText.Remove(key);
        }

        public static bool TrySkipEncryptedWrite(string path, string plainText)
        {
            if (string.IsNullOrEmpty(path)) return false;
            string key = NormalizePathKey(path);
            bool match;
            bool pending = false;
            if (AsyncWrites || ReadPendingCount() > 0)
            {
                lock (s_asyncLock)
                {
                    lock (s_cacheLock)
                    {
                        string prev;
                        match = s_lastEncryptedPlain.TryGetValue(key, out prev) && string.Equals(prev, plainText, StringComparison.Ordinal);
                    }
                    if (!match) return false;
                    pending = IsPendingOrInFlightKeyLocked(key);
                }
            }
            else
            {
                lock (s_cacheLock)
                {
                    string prev;
                    match = s_lastEncryptedPlain.TryGetValue(key, out prev) && string.Equals(prev, plainText, StringComparison.Ordinal);
                }
                if (!match) return false;
            }
            if (!pending && !File.Exists(path))
            {
                InvalidatePath(path);
                return false;
            }
            Interlocked.Increment(ref CoalescedEncryptedWrites);
            return true;
        }

        public static void RecordEncryptedWrite(string path, string plainText)
        {
            if (string.IsNullOrEmpty(path)) return;
            string key = NormalizePathKey(path);
            lock (s_cacheLock)
            {
                RecordEncryptedWriteKeyLocked(key, plainText);
            }
        }

        public static bool TrySkipRawWrite(string path, string content)
        {
            if (string.IsNullOrEmpty(path)) return false;
            if (content != null && content.StartsWith(Header, StringComparison.Ordinal)) return false;
            string key = NormalizePathKey(path);
            bool match;
            bool pending = false;
            if (AsyncWrites || ReadPendingCount() > 0)
            {
                lock (s_asyncLock)
                {
                    lock (s_cacheLock)
                    {
                        string prev;
                        match = s_lastRawText.TryGetValue(key, out prev) && string.Equals(prev, content, StringComparison.Ordinal);
                    }
                    if (!match) return false;
                    pending = IsPendingOrInFlightKeyLocked(key);
                }
            }
            else
            {
                lock (s_cacheLock)
                {
                    string prev;
                    match = s_lastRawText.TryGetValue(key, out prev) && string.Equals(prev, content, StringComparison.Ordinal);
                }
                if (!match) return false;
            }
            if (!pending && !File.Exists(path))
            {
                InvalidatePath(path);
                return false;
            }
            Interlocked.Increment(ref CoalescedRawWrites);
            return true;
        }

        public static void RecordRawWrite(string path, string content)
        {
            if (string.IsNullOrEmpty(path)) return;
            if (content != null && content.StartsWith(Header, StringComparison.Ordinal)) return;
            string key = NormalizePathKey(path);
            lock (s_cacheLock)
            {
                RecordRawWriteKeyLocked(key, content);
            }
        }

        public static void InvalidatePath(string path)
        {
            if (string.IsNullOrEmpty(path)) return;
            string key = NormalizePathKey(path);
            lock (s_cacheLock)
            {
                InvalidatePathKeyLocked(key);
            }
        }

        public static void InvalidateUnder(string prefix)
        {
            if (string.IsNullOrEmpty(prefix)) return;
            string norm = NormalizePathKey(prefix);
            lock (s_cacheLock)
            {
                RemoveKeysUnder(s_lastEncryptedPlain, norm);
                RemoveKeysUnder(s_lastRawText, norm);
                s_lastLargePlain = null;
            }
            Action cb = OnDirCacheInvalidated;
            if (cb != null) cb();
        }

        public static void ResetWriteCache()
        {
            FlushAll();
            lock (s_asyncLock)
            {
                s_latestGenByKey.Clear();
                s_nextGen = 0;
                lock (s_cacheLock)
                {
                    s_lastEncryptedPlain.Clear();
                    s_lastRawText.Clear();
                    s_lastLargePlain = null;
                    s_recentPlain0 = null;
                    s_recentCipher0 = null;
                    s_recentPlain1 = null;
                    s_recentCipher1 = null;
                    s_recentSlot = 0;
                    CoalescedEncryptedWrites = 0;
                    CoalescedRawWrites = 0;
                    ReusedCiphertexts = 0;
                    AsyncEnqueuedWrites = 0;
                    CoalescedQueuedWrites = 0;
                    AsyncCompletedWrites = 0;
                    AsyncFlushWaits = 0;
                }
            }
            Action cb = OnDirCacheInvalidated;
            if (cb != null) cb();
        }

        static void RemoveKeysUnder(Dictionary<string, string> dict, string normPrefix)
        {
            if (dict.Count == 0) return;
            List<string> toRemove = null;
            foreach (string k in dict.Keys)
            {
                if (PathIsUnder(k, normPrefix))
                {
                    if (toRemove == null) toRemove = new List<string>();
                    toRemove.Add(k);
                }
            }
            if (toRemove != null)
            {
                for (int i = 0; i < toRemove.Count; i++) dict.Remove(toRemove[i]);
            }
        }

        // ---------------------------------------------------------------- pooled buffers & GF(2^8)

        static byte[] RentBytes(int minSize)
        {
            byte[] buf = Interlocked.Exchange(ref s_pooledBytes, null);
            if (buf != null && buf.Length >= minSize) return buf;
            int cap = minSize < 1024 ? 1024 : minSize;
            return new byte[cap];
        }

        static void ReturnBytes(byte[] buf)
        {
            if (buf != null && buf.Length <= MaxPooledBytes)
                Interlocked.Exchange(ref s_pooledBytes, buf);
        }

        static byte Mul2(byte b)
        {
            return (byte)((b << 1) ^ ((b & 0x80) != 0 ? 0x1b : 0));
        }
    }
}
