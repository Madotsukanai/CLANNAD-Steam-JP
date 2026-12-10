#!/usr/bin/env python3
import argparse, atexit, hashlib, json, os, re, shutil, struct, subprocess, sys, tempfile, urllib.request
from bisect import bisect_left
from collections import Counter, defaultdict
from pathlib import Path

if sys.platform == 'win32':
    for _s in (sys.stdout, sys.stderr):
        try:
            _s.reconfigure(encoding='utf-8', errors='replace')
        except Exception:
            pass
    DEFAULT_GAME = Path(os.environ.get('ProgramFiles(x86)', r'C:\Program Files (x86)')) / 'Steam' / 'steamapps' / 'common' / 'CLANNAD'
else:
    DEFAULT_GAME = Path.home() / '.local/share/Steam/steamapps/common/CLANNAD'

# -------------------- crypto / lzss / dbs / gameexe --------------------
CLANNAD_KEY = bytes([0x3B,0x54,0xDC,0x74,0x2F,0xBA,0x0C,0xD6,0xAC,0x08,0xD2,0x23,0xEC,0x60,0xA9,0x2E])
DBS_KEY = bytes([0x2D,0x62,0xF4,0x89]*4)
DECRYPT2_T0 = bytes([
    0x70,0xF8,0xA6,0xB0,0xA1,0xA5,0x28,0x4F,0xB5,0x2F,0x48,0xFA,0xE1,0xE9,0x4B,0xDE,
    0xB7,0x4F,0x62,0x95,0x8B,0xE0,0x03,0x80,0xE7,0xCF,0x0F,0x6B,0x92,0x01,0xEB,0xF8,
    0xA2,0x88,0xCE,0x63,0x04,0x38,0xD2,0x6D,0x8C,0xD2,0x88,0x76,0xA7,0x92,0x71,0x8F,
    0x4E,0xB6,0x8D,0x01,0x79,0x88,0x83,0x0A,0xF9,0xE9,0x2C,0xDB,0x67,0xDB,0x91,0x14,
    0xD5,0x9A,0x4E,0x79,0x17,0x23,0x08,0x96,0x0E,0x1D,0x15,0xF9,0xA5,0xA0,0x6F,0x58,
    0x17,0xC8,0xA9,0x46,0xDA,0x22,0xFF,0xFD,0x87,0x12,0x42,0xFB,0xA9,0xB8,0x67,0x6C,
    0x91,0x67,0x64,0xF9,0xD1,0x1E,0xE4,0x50,0x64,0x6F,0xF2,0x0B,0xDE,0x40,0xE7,0x47,
    0xF1,0x03,0xCC,0x2A,0xAD,0x7F,0x34,0x21,0xA0,0x64,0x26,0x98,0x6C,0xED,0x69,0xF4,
    0xB5,0x23,0x08,0x6E,0x7D,0x92,0xF6,0xEB,0x93,0xF0,0x7A,0x89,0x5E,0xF9,0xF8,0x7A,
    0xAF,0xE8,0xA9,0x48,0xC2,0xAC,0x11,0x6B,0x2B,0x33,0xA7,0x40,0x0D,0xDC,0x7D,0xA7,
    0x5B,0xCF,0xC8,0x31,0xD1,0x77,0x52,0x8D,0x82,0xAC,0x41,0xB8,0x73,0xA5,0x4F,0x26,
    0x7C,0x0F,0x39,0xDA,0x5B,0x37,0x4A,0xDE,0xA4,0x49,0x0B,0x7C,0x17,0xA3,0x43,0xAE,
    0x77,0x06,0x64,0x73,0xC0,0x43,0xA3,0x18,0x5A,0x0F,0x9F,0x02,0x4C,0x7E,0x8B,0x01,
    0x9F,0x2D,0xAE,0x72,0x54,0x13,0xFF,0x96,0xAE,0x0B,0x34,0x58,0xCF,0xE3,0x00,0x78,
    0xBE,0xE3,0xF5,0x61,0xE4,0x87,0x7C,0xFC,0x80,0xAF,0xC4,0x8D,0x46,0x3A,0x5D,0xD0,
    0x36,0xBC,0xE5,0x60,0x77,0x68,0x08,0x4F,0xBB,0xAB,0xE2,0x78,0x07,0xE8,0x73,0xBF,
])

def _crypt1_xor(buf, key):
    b=bytearray(buf); klen=len(key)
    for i in range(len(b)): b[i]^=key[i%klen]
    return bytes(b)

def _c2(buf, table):
    b=bytearray(buf)
    for i in range(len(b)): b[i]^=table[i%256]
    return bytes(b)

DECRYPT3_K0=(14,199,144,113)
DECRYPT3_K1=(53,241,155,73)
DECRYPT3_R=(0,1,1,0,0,0,1,1,0,0,0,1,1,0,0,0,1,1,0,0,1,1,1,0,0,1,1,1,0,0,1,1,0,0,0,1,0,0,0,0,1,0,0,0,0,1,0,0,1,1,0,1,1,1,1,0,1,1,1,1,0,1,1,1,1,1,1,0,0,1,1,1,0,0,1,1,1,0,0,1)

def _crypt3(buf):
    b=bytearray(buf); kindex=0; rindex=0
    for i in range(len(b)):
        key=DECRYPT3_K1 if DECRYPT3_R[rindex] else DECRYPT3_K0
        b[i]^=key[kindex]; kindex+=1
        if kindex>3:
            kindex=0; rindex+=1
            if rindex>=len(DECRYPT3_R): rindex=0
    return bytes(b)

def lzss_decompress(src, tolerant=True):
    arc_size, org_size = struct.unpack('II', src[:8])
    out=bytearray(); pos=8; end=min(arc_size,len(src))
    try:
        while len(out)<org_size and pos<end:
            flags=src[pos]; pos+=1
            for _ in range(8):
                if len(out)>=org_size or pos>=end: raise StopIteration
                if flags&1:
                    out.append(src[pos]); pos+=1
                else:
                    if pos+2>end: raise StopIteration
                    token=src[pos]|(src[pos+1]<<8); pos+=2
                    off=token>>4; ln=(token&0xF)+2
                    if off==0 or off>len(out): raise StopIteration
                    for _ in range(ln):
                        if len(out)>=org_size: break
                        out.append(out[len(out)-off])
                flags>>=1
    except StopIteration:
        pass
    if len(out)<org_size: out+=b'\x00'*(org_size-len(out))
    return bytes(out[:org_size])

def lzss_compress_literals(data):
    org=len(data); out=bytearray(); i=0; n=len(data)
    while i<n:
        flag_pos=len(out); out.append(0); flags=0
        for bit in range(8):
            if i>=n: break
            flags |= (1<<bit); out.append(data[i]); i+=1
        out[flag_pos]=flags
    return struct.pack('II', len(out)+8, org)+bytes(out)

def lzss32_decompress(src):
    arc_size, org_size = struct.unpack('II', src[:8])
    out=bytearray(); pos=8; end=min(arc_size,len(src))
    while len(out)<org_size and pos<end:
        flags=src[pos]; pos+=1
        for _ in range(8):
            if len(out)>=org_size or pos>=end: break
            if flags&1:
                out+=src[pos:pos+3]; out.append(255); pos+=3
            else:
                if pos+2>end: break
                token=src[pos]|(src[pos+1]<<8); pos+=2
                off=(token>>4)<<2; length=((token&0xF)+1)<<2
                for _ in range(length):
                    if len(out)>=org_size: break
                    out.append(out[len(out)-off])
            flags>>=1
    if len(out)!=org_size: out=out[:org_size]+b'\x00'*(max(0,org_size-len(out)))
    return bytes(out)

def lzss_compress(data, literal_size=1, max_chain_scan=64):
    """Greedy LZSS encoder compatible with Siglus (byte LZSS or 24bpp LZSS32)."""
    bgra_indexing = literal_size == 3
    unit = literal_size
    if not bgra_indexing:
        org_size=len(data); max_units=17; min_units=2; max_off=0xFFF
    else:
        org_size=(len(data)//3)*4; max_units=16; min_units=1; max_off=0xFFF*3
    key_bytes=3 if bgra_indexing else 2
    buckets=defaultdict(list); out=bytearray(); flag_pos=None; bit=8
    n=len(data); dw_total=n//3; good_enough=max_units-4
    def record(pos):
        if pos>=unit and pos+key_bytes<=n: buckets[data[pos:pos+key_bytes]].append(pos)
    def new_block():
        nonlocal flag_pos,bit; flag_pos=len(out); out.append(0); bit=0
    if data: new_block()
    ptr=0
    while ptr<n:
        if bit==8: new_block()
        best_off=0; best_len=0
        if ptr>=(3 if bgra_indexing else 1) and ptr+key_bytes<=n:
            key=data[ptr:ptr+key_bytes]; chain=buckets.get(key)
            if chain:
                i=bisect_left(chain, ptr-max_off); j=len(chain)
                if j-i>max_chain_scan: i=j-max_chain_scan
                if bgra_indexing:
                    remaining_dw=dw_total-ptr//3
                    stop_u=max_units if remaining_dw>max_units else remaining_dw-1
                    if remaining_dw<=1: stop_u=0
                else:
                    stop_u=max_units
                    if ptr+stop_u>n: stop_u=n-ptr
                if stop_u>=min_units:
                    stop_b=stop_u*unit; p2=ptr+stop_b
                    for k in range(j-1,i-1,-1):
                        cand_pos=chain[k]; off=ptr-cand_pos
                        if bgra_indexing and (off%3 or off<3): continue
                        if data[cand_pos:cand_pos+stop_b]==data[ptr:p2]: m=stop_b
                        else:
                            lo_,hi_=0,stop_b
                            while lo_<hi_:
                                mid=(lo_+hi_+1)>>1
                                if data[cand_pos:cand_pos+mid]==data[ptr:ptr+mid]: lo_=mid
                                else: hi_=mid-1
                            m=lo_
                        n_units=m//unit
                        if n_units>=min_units and n_units>best_len:
                            best_len=n_units; best_off=off if not bgra_indexing else off//3
                            if best_len>=max_units or best_len>=good_enough: break
        use_copy=best_len>=min_units
        if use_copy and (ptr//unit)+best_len>=org_size//unit: use_copy=False
        if use_copy:
            if not bgra_indexing:
                v=(best_off<<4)|(best_len-2); out.append(v&0xFF); out.append(v>>8)
                for i in range(best_len): record(ptr+i)
                ptr+=best_len
            else:
                v=((best_off&0xFFF)<<4)|(best_len-1); out.append(v&0xFF); out.append(v>>8)
                for i in range(best_len): record(ptr+i*3)
                ptr+=best_len*3
        else:
            out[flag_pos]|=1<<bit; out+=data[ptr:ptr+unit]; record(ptr); ptr+=unit
        bit+=1
    return struct.pack('II', len(out)+8, org_size)+bytes(out)

DBS_HDR='7I'
class Dbs:
    def __init__(self, blob, is_utf):
        self.is_utf=is_utf
        vals=struct.unpack(DBS_HDR, blob[:28])
        (self.file_size,self.line_count,self.data_count,self.line_index_offset,
         self.data_format_offset,self.line_data_index_offset,self.text_offset)=vals
        off=self.line_index_offset
        self.line_index=list(struct.unpack('%di'%self.line_count, blob[off:off+self.line_count*4]))
        off=self.data_format_offset
        self.data_index=[]; self.data_type=[]
        for _ in range(self.data_count):
            idx,ty=struct.unpack('II',blob[off:off+8]); off+=8
            self.data_index.append(idx); self.data_type.append(ty)
        off=self.line_data_index_offset
        raw=struct.unpack('%dI'%(self.line_count*self.data_count), blob[off:off+self.line_count*self.data_count*4])
        self.rows=[]
        for m in range(self.line_count):
            row=[]
            for n in range(self.data_count):
                v=raw[m*self.data_count+n]
                if self.data_type[n]==0x53:
                    p=self.text_offset+v
                    if is_utf:
                        end=p
                        while end+1<len(blob) and (blob[end]!=0 or blob[end+1]!=0):
                            end+=2
                        row.append(blob[p:end].decode('utf-16-le','replace'))
                    else:
                        end=blob.index(b'\x00',p)
                        row.append(blob[p:end].decode('cp932','replace'))
                else:
                    row.append(v)
            self.rows.append(row)
    def to_blob(self):
        strings=[]; offsets={}
        for m in range(self.line_count):
            for n in range(self.data_count):
                if self.data_type[n]==0x53:
                    strings.append(((m,n), self.rows[m][n]))
        text_off=28 + self.line_count*4 + self.data_count*8 + self.line_count*self.data_count*4
        blob=bytearray(text_off)
        struct.pack_into(DBS_HDR, blob, 0, 0, self.line_count,self.data_count,28,
                         28+self.line_count*4, 28+self.line_count*4+self.data_count*8, text_off)
        for i,li in enumerate(self.line_index): struct.pack_into('i',blob,28+i*4,li)
        for n,(di,ty) in enumerate(zip(self.data_index,self.data_type)):
            struct.pack_into('II',blob,28+self.line_count*4+n*8,di,ty)
        cursor=0
        for key,s in strings:
            offsets[key]=cursor
            raw=s.encode('utf-16-le' if self.is_utf else 'cp932','replace')
            term=b'\x00\x00' if self.is_utf else b'\x00'
            blob+=raw+term; cursor+=len(raw)+len(term)
        base=28+self.line_count*4+self.data_count*8
        for m in range(self.line_count):
            for n in range(self.data_count):
                v=offsets[(m,n)] if self.data_type[n]==0x53 else self.rows[m][n]
                struct.pack_into('I',blob,base+(m*self.data_count+n)*4,v)
        struct.pack_into('I',blob,0,text_off+cursor)
        pad=(-len(blob))%32 or 32
        blob+=b'\x00'*pad
        return bytes(blob)

def decrypt_dbs_bytes(raw):
    is_utf = raw[:4]!=b'\x00\x00\x00\x00'
    body=_crypt1_xor(raw[4:], DBS_KEY)
    comp,decomp=struct.unpack('II',body[:8])
    data=lzss_decompress(body[:8]+body[8:comp], tolerant=True)
    return is_utf,_crypt3(data)

def decrypt_dbs(path):
    return decrypt_dbs_bytes(Path(path).read_bytes())

def encrypt_dbs(blob, is_utf=True):
    data=lzss_compress_literals(_crypt3(blob))
    full=_crypt1_xor(data, DBS_KEY)
    return (b'\x01\x00\x00\x00' if is_utf else b'\x00\x00\x00\x00')+full

DECRYPT2_T1=bytes([216,41,185,22,61,26,118,208,135,155,45,12,123,209,169,25,34,159,145,115,106,53,177,126,209,181,231,230,213,245,6,214,186,191,243,69,63,241,97,221,76,103,106,111,116,236,122,111,38,116,14,219,39,76,165,241,14,45,112,196,64,93,79,218,158,197,73,123,189,232,223,238,202,244,146,222,228,118,16,221,42,82,220,115,78,84,140,48,61,154,178,155,184,147,41,85,250,122,201,218,16,151,229,182,35,2,221,56,76,155,31,154,213,73,233,52,15,40,45,27,82,57,92,54,137,86,167,150,20,190,46,197,62,8,95,71,169,223,136,159,212,204,105,31,48,159,231,205,128,69,243,231,42,29,22,178,241,84,200,108,43,13,212,101,247,227,54,212,165,59,209,121,76,84,240,42,180,178,86,69,46,171,123,136,197,250,116,173,3,184,158,213,245,111,220,250,68,73,49,246,131,50,255,194,177,233,225,152,61,111,49,13,172,177,8,131,157,13,16,209,65,249,0,186,26,207,19,113,228,134,33,47,35,101,195,69,160,195,146,72,157,234,221,49,44,233,226,16,34,170,225,173,44,196,45,127])

def gameexe_unpack(path):
    raw=Path(path).read_bytes()
    data=_c2(raw[8:], DECRYPT2_T1)
    data=_crypt1_xor(data, CLANNAD_KEY)
    comp,decomp=struct.unpack('II', data[:8])
    return lzss_decompress(data[:8]+data[8:comp], tolerant=True)

def gameexe_pack(raw):
    body=lzss_compress_literals(raw)
    data=_crypt1_xor(body, CLANNAD_KEY)
    data=_c2(data, DECRYPT2_T1)
    return b'\x00\x00\x00\x00\x01\x00\x00\x00' + data

# -------------------- scene pck --------------------
SCENE_PATCH = {
    "_cl_forclannad": {
        25: ("【女孩】", ("dbjp","【女孩】")),
        37: ("伊吹老师", "伊吹さん"),
        39: ("伊吹老师", "伊吹先生"),
        56: ("冈崎", "岡崎"),
        57: ("同学", "さん"),
        79: ("冈崎", "岡崎"),
        80: ("同学", "さん"),
        105: ("冈崎", "岡崎"),
        106: ("同学", "さん"),
        135: ("冈崎", "岡崎"),
        136: ("同学", "さん"),
        114: ("女孩", ("dbjp","女孩")),
        123: ("女孩", ("dbjp","女孩")),
    },
}

_cn2jp_cache={}
def load_cn2jp(game, force=False):
    key=str(game)
    if not force and key in _cn2jp_cache: return _cn2jp_cache[key]
    out={}
    for p in sorted((game/'dat').glob('*.dbs')):
        try:
            is_utf,blob=decrypt_dbs(p); d=Dbs(blob,is_utf)
        except Exception: continue
        if 0 not in d.data_index or 2 not in d.data_index: continue
        c0=d.data_index.index(0); c2=d.data_index.index(2)
        for row in d.rows:
            jp,cn=row[c0],row[c2]
            if isinstance(jp,str) and jp and isinstance(cn,str) and cn and jp!=cn:
                out.setdefault(cn,jp)
    _cn2jp_cache[key]=out
    return out

def resolve_scene_text(new_text, cn2jp):
    if isinstance(new_text,tuple) and new_text[0]=='dbjp':
        key=new_text[1]
        if key in cn2jp: return cn2jp[key]
        if key.startswith('【') and key.endswith('】') and key[1:-1] in cn2jp:
            return '【'+cn2jp[key[1:-1]]+'】'
        return key
    return new_text

def _scene_decode(blob):
    data=_crypt1_xor(blob, CLANNAD_KEY)
    return lzss_decompress(_c2(data, DECRYPT2_T0), tolerant=False)

def _scene_lz_ok(buf):
    arc,org=struct.unpack_from('II',buf,0)
    end,p,n=min(arc,len(buf)),8,0
    while True:
        if p>=end: return n==org
        flag=buf[p]; p+=1
        for _ in range(8):
            if n==org: return True
            if n>org or p>=end: return False
            if flag&1:
                p+=1; n+=1
            else:
                if p+2>end: return False
                token=buf[p]|(buf[p+1]<<8); p+=2
                off=token>>4
                if off==0 or off>n: return False
                n+=(token&15)+2
            flag>>=1

def _scene_encode(ss, fit_len):
    best=None
    for chain in (64,256,2048):
        compressed=lzss_compress(ss,max_chain_scan=chain)
        if best is None or len(compressed)<len(best): best=compressed
        if len(best)<=fit_len: break
    fitted=False
    if len(best)<=fit_len:
        _,org=struct.unpack_from('II',best,0)
        best=struct.pack('II',fit_len,org)+best[8:]+bytes(fit_len-len(best))
        fitted=True
    if not _scene_lz_ok(best):
        raise RuntimeError('SceneJP圧縮データがエンジン基準の検証に失敗しました')
    if lzss_decompress(best,tolerant=False)!=ss:
        raise RuntimeError('SceneJP圧縮データの往復検証に失敗しました')
    return _crypt1_xor(_c2(best,DECRYPT2_T0),CLANNAD_KEY),fitted

def _xor_scene_u16(data,key):
    if not data: return data
    repeated=struct.pack('<H',key)*(len(data)//2)
    return (int.from_bytes(data,'little')^int.from_bytes(repeated,'little')).to_bytes(len(data),'little')

def _scene_table(scene):
    header=list(struct.unpack_from('33I',scene,0))
    entries=[struct.unpack_from('II',scene,header[3]+8*i) for i in range(header[4])]
    return header,entries

def _scene_string(scene,header,entries,index):
    offset,length=entries[index]
    raw=scene[header[5]+offset*2:header[5]+(offset+length)*2]
    return _xor_scene_u16(raw,(28807*index)&0xffff).decode('utf-16-le',errors='replace')

def _scene_edit(scene,edits):
    header,entries=_scene_table(scene)
    index_offset,count,string_offset=header[3],header[4],header[5]
    units=sum(length for _,length in entries)
    old_end=string_offset+units*2
    order=sorted((i for i in range(count) if entries[i][1]),key=lambda i:entries[i][0])
    cursor=0
    for i in order:
        if entries[i][0]!=cursor:
            raise ValueError('SceneJP文字列領域が連続していません')
        cursor+=entries[i][1]
    for i in edits:
        if not 0<=i<count or entries[i][1]==0:
            raise ValueError('SceneJP文字列index %d は範囲外または長さ0です'%i)
    if index_offset+8*count>string_offset:
        raise ValueError('SceneJP索引表と文字列領域が重なっています')
    area,new_entries,cursor=bytearray(),list(entries),0
    for i in order:
        offset,length=entries[i]
        encoded=(_xor_scene_u16(edits[i].encode('utf-16-le'),(28807*i)&0xffff)
                 if i in edits else scene[string_offset+offset*2:string_offset+(offset+length)*2])
        new_entries[i]=(cursor,len(encoded)//2)
        cursor+=len(encoded)//2
        area+=encoded
    delta=len(area)-units*2
    for i in range(1,32,2):
        if i in (3,5): continue
        if header[i]<old_end:
            raise ValueError('SceneJP文字列領域より前にあるセクション(offset field %d)'%i)
        header[i]+=delta
    result=bytearray(struct.pack('33I',*header))
    result+=scene[132:index_offset]
    result+=b''.join(struct.pack('II',*entry) for entry in new_entries)
    result+=scene[index_offset+8*count:string_offset]
    result+=area
    result+=scene[old_end:]
    return bytes(result)

def _scene_verify(old,new,edits):
    old_header,old_entries=_scene_table(old)
    new_header,new_entries=_scene_table(new)
    if old_header[4]!=new_header[4]:
        raise RuntimeError('SceneJP文字列数が変わりました')
    for i in range(old_header[4]):
        expected=edits.get(i)
        if expected is None: expected=_scene_string(old,old_header,old_entries,i)
        if _scene_string(new,new_header,new_entries,i)!=expected:
            raise RuntimeError('SceneJP string %d mismatch'%i)
    old_end=old_header[5]+sum(length for _,length in old_entries)*2
    new_end=new_header[5]+sum(length for _,length in new_entries)*2
    if old[old_end:]!=new[new_end:]:
        raise RuntimeError('SceneJP文字列領域の後続データが変わりました')
    delta=new_end-old_end
    for i in range(1,32,2):
        if i not in (3,5) and new_header[i]!=old_header[i]+delta:
            raise RuntimeError('SceneJP header field %d'%i)

class ScenePck:
    def __init__(self,raw):
        self.raw=raw
        values=struct.unpack_from('23I',raw,0)
        if values[0]!=92: raise ValueError('想定外のSceneZH.pckヘッダ長: %d'%values[0])
        name_index,name_count,name_offset,name_size=values[13:17]
        scene_count=values[18]
        if name_count!=scene_count or name_size!=scene_count or values[20]!=scene_count:
            raise ValueError('SceneZH.pckのシーン数が一致しません')
        self.info_offset,self.data_offset,self.count=values[17],values[19],scene_count
        if self.info_offset+8*scene_count!=self.data_offset:
            raise ValueError('SceneZH.pckのsceneInfo/sceneDataが連続していません')
        self.names=[]
        for i in range(name_count):
            offset,length=struct.unpack_from('II',raw,name_index+8*i)
            self.names.append(raw[name_offset+offset*2:name_offset+(offset+length)*2].decode('utf-16-le'))
        self.info=[struct.unpack_from('II',raw,self.info_offset+8*i) for i in range(scene_count)]
        end=0
        for offset,length in self.info:
            if offset!=end: raise ValueError('SceneZH.pckのシーンデータが連続していません')
            end=offset+length
        self.tail=raw[self.data_offset+end:]

    def blob(self,index):
        offset,length=self.info[index]
        return self.raw[self.data_offset+offset:self.data_offset+offset+length]

    def build(self,new_blobs):
        blobs=[new_blobs.get(i,self.blob(i)) for i in range(self.count)]
        entries=[]; offset=0
        for blob in blobs:
            entries.append(struct.pack('II',offset,len(blob)))
            offset+=len(blob)
        return self.raw[:self.info_offset]+b''.join(entries)+b''.join(blobs)+self.tail

def build_scene_jp(src,out,log=print,cn2jp=None):
    src,out=Path(src),Path(out)
    if not src.is_file(): raise RuntimeError('SceneZH.pckが見つかりません: %s'%src)
    original=src.read_bytes()
    pck=ScenePck(original)
    log('[scene] %s: %dシーン / 未参照データ %d bytes保持'%(src.name,pck.count,len(pck.tail)))
    indices={name:i for i,name in enumerate(pck.names)}
    if cn2jp is None: cn2jp={}
    new_blobs={}; shifted=False
    for scene,items in SCENE_PATCH.items():
        if scene not in indices: raise RuntimeError('SceneJP対象シーンが見つかりません: %s'%scene)
        index=indices[scene]
        decoded=_scene_decode(pck.blob(index))
        header,entries=_scene_table(decoded)
        edits={}
        for string_index,(old_text,new_text_raw) in sorted(items.items()):
            new_text=resolve_scene_text(new_text_raw,cn2jp)
            current=_scene_string(decoded,header,entries,string_index)
            if current not in (old_text,new_text):
                raise RuntimeError('%s[%d] が想定外です: %r (期待 %r)'%(scene,string_index,current,old_text))
            if current!=new_text:
                edits[string_index]=new_text
                log('[scene] %s[%d] %r -> %r'%(scene,string_index,current,new_text))
        if not edits:
            log('[scene] %s: 変更なし'%scene)
            continue
        modified=_scene_edit(decoded,edits)
        _scene_verify(decoded,modified,edits)
        blob,fitted=_scene_encode(modified,len(pck.blob(index)))
        if not fitted:
            shifted=True
            log('[scene] WARNING: %s blobが元サイズから %+d bytes変化'%(scene,len(blob)-len(pck.blob(index))))
        new_blobs[index]=blob
    data=pck.build(new_blobs)
    check=ScenePck(data)
    if check.names!=pck.names or check.tail!=pck.tail:
        raise RuntimeError('SceneJP.pck構造検証に失敗しました')
    for i in range(pck.count):
        if i not in new_blobs:
            if check.blob(i)!=pck.blob(i):
                raise RuntimeError('未変更シーンが変化しました: %s'%pck.names[i])
    for i in new_blobs:
        scene=pck.names[i]
        decoded=_scene_decode(check.blob(i))
        header,entries=_scene_table(decoded)
        for string_index,(_,new_text_raw) in SCENE_PATCH[scene].items():
            new_text=resolve_scene_text(new_text_raw,cn2jp)
            if _scene_string(decoded,header,entries,string_index)!=new_text:
                raise RuntimeError('SceneJP反映NG: %s[%d]'%(scene,string_index))
    if not shifted and len(data)!=len(original):
        raise RuntimeError('SceneJPのファイルサイズが変化しました')
    log('[scene] 検証OK: %dシーン / %d -> %d bytes'%(pck.count,len(original),len(data)))
    return atomic_write(out,data)

# -------------------- conversion logic --------------------
KANA=re.compile(r'[\u3040-\u30ff]'); HAN=re.compile(r'[\u4e00-\u9fff]')
SC_ONLY=re.compile('[设显键选项载读档录话语声乐样关闭击页辑结继续应战图标题队这个们说时对开]')
QUOTED=re.compile(r'"([^"]*)"')
OVERRIDES={('text03.dbs',11513):'',('text03.dbs',11514):''}

def classify(s):
    if SC_ONLY.search(s): return 'ZH!'
    if HAN.search(s) and not KANA.search(s) and len(s)>1: return 'ZH?'
    return 'ok'

def atomic_write(dst,data):
    dst=Path(dst); dst.parent.mkdir(parents=True,exist_ok=True)
    if dst.exists() and dst.read_bytes()==data: return False
    tmp=dst.with_name(dst.name+'.tmp'); tmp.write_bytes(data); tmp.replace(dst); return True

def convert_gameexe_text(text):
    lines=text.splitlines(); keys={}
    for no,ln in enumerate(lines):
        s=ln.strip()
        if s.startswith('#') and '=' in s: keys.setdefault(s.split('=',1)[0].strip(),[]).append(no)
    for key,nos in keys.items():
        if len(nos)<2: continue
        first=QUOTED.findall(lines[nos[0]])
        for no in nos[1:]:
            strs=QUOTED.findall(lines[no])
            if not strs or all(classify(s)=='ok' for s in strs): continue
            if len(strs)!=len(first): continue
            out,pos,qi=[],0,0
            for m in QUOTED.finditer(lines[no]):
                out.append(lines[no][pos:m.start()]); out.append('"%s"'%first[qi]); qi+=1; pos=m.end()
            out.append(lines[no][pos:]); lines[no]=''.join(out)
    repl=[('NotoSansMonoCJKsc-Regular.otf','NotoSansMonoCJKjp-Regular.otf'),
          ('Noto Sans Mono CJK SC Regular','Noto Sans Mono CJK JP'),
          ('Noto Sans Mono CJK SC','Noto Sans Mono CJK JP'),
          ('Noto Sans Mono CJK JP Regular','Noto Sans Mono CJK JP'),
          ('畫面暗転','画面暗転'),('聲の再生中','声の再生中')]
    for o,r in repl: lines=[ln.replace(o,r) for ln in lines]
    new='\n'.join(lines)+('\n' if text.endswith('\n') else '')
    return new

def convert_dbs(path):
    name=Path(path).name
    lang_target = (name.startswith('text') and name.endswith('.dbs')) or name in ('config_table.dbs','cgmodetbl.dbs','config_parts.dbs','name_replace.dbs')
    if not lang_target: return None,0,0
    is_utf,blob=decrypt_dbs(path); d=Dbs(blob,is_utf)
    changed=warn=0
    if name=='name_replace.dbs':
        # patch準拠: 列2(置換先プレースホルダ)を列0(表示名)に合わせて日本語化
        for r,row in enumerate(d.rows):
            if len(row)>2 and isinstance(row[0],str) and isinstance(row[2],str) and row[2]!=row[0]:
                row[2]=row[0]; changed+=1
        if changed==0: return None,0,0
        out=encrypt_dbs(d.to_blob(), is_utf)
        return out,changed,0
    if name=='config_parts.dbs':
        # フルスクリーンのトグルスイッチ(行6)を少し左に移動 (x: 312 -> 287)
        if len(d.rows)>6 and d.rows[6][0]=='_SYSTEM_RADIO_BUTTON' and d.rows[6][1]==312:
            d.rows[6][1]=287; changed+=1
        if changed==0: return None,0,0
        out=encrypt_dbs(d.to_blob(), is_utf)
        return out,changed,0
    JP,CN,STR=0,2,0x53
    if JP not in d.data_index or CN not in d.data_index: return None,0,0
    c0=d.data_index.index(JP); c2=d.data_index.index(CN)
    if d.data_type[c0]!=STR or d.data_type[c2]!=STR: return None,0,0
    for r,row in enumerate(d.rows):
        if row[c0]=='' and row[c2]!='':
            ov=OVERRIDES.get((name,r+1))
            if ov is None: warn+=1; continue
            row[c0]=ov
        if row[c2]!=row[c0]:
            row[c2]=row[c0]; changed+=1
    if changed==0: return None,0,warn
    out=encrypt_dbs(d.to_blob(), is_utf)
    u2,b2=decrypt_dbs_bytes(out)
    d2=Dbs(b2,u2); c02=d2.data_index.index(JP); c22=d2.data_index.index(CN)
    for rr,row in enumerate(d2.rows):
        if row[c02]=='' and row[c22]!='': continue
        if row[c22]!=row[c02]:
            raise RuntimeError('DBS JP/CN mismatch: %s row %d' % (name, rr+1))
    return out,changed,warn

# -------------------- network assets --------------------
PROXY_REPO='Madotsukanai/CLANNAD-Steam-JP'
PROXY_ASSET='steam_api.dll'
FONT_URL='https://github.com/notofonts/noto-cjk/raw/refs/heads/main/Sans/Mono/NotoSansMonoCJKjp-Regular.otf'
FONT_NAME='NotoSansMonoCJKjp-Regular.otf'
FONT_SHA256='4d01725be822d144cf9a56ade981e6fb920cd7a610b8fc24cc601a920beea5b9'

def _pick_unit(n):
    units=('B','KB','MB','GB')
    v=float(n); u=0
    while v>=1024 and u<len(units)-1:
        v/=1024; u+=1
    return units[u]

def _fmt_size(n, unit):
    units=('B','KB','MB','GB')
    v=float(n)/(1024**units.index(unit))
    if unit=='B':
        return f'{int(v)} {unit}'
    return f'{v:.1f} {unit}'

_curl_bin_cache=[]
def _curl_bin():
    """curl があればそのパスを返す (なければ None)。"""
    if not _curl_bin_cache:
        _curl_bin_cache.append(shutil.which('curl'))
    return _curl_bin_cache[0]

def _curl_get(url, headers=None, progress=True):
    """curl で URL を取得して bytes を返す。curl が無い場合は None。"""
    curl=_curl_bin()
    if not curl: return None
    fd,tmp=tempfile.mkstemp(prefix='clannad_dl_'); os.close(fd)
    try:
        cmd=[curl,'-L','--fail','--retry','3','--retry-delay','2','--connect-timeout','20']
        cmd+=['--progress-bar'] if progress else ['--silent','--show-error']
        cmd+=['-o',tmp]
        for k,v in (headers or {}).items():
            cmd+=['-H',f'{k}: {v}']
        cmd.append(url)
        r=subprocess.run(cmd)
        if r.returncode!=0:
            raise RuntimeError('curl failed (exit %d): %s'%(r.returncode,url))
        return Path(tmp).read_bytes()
    finally:
        try: os.unlink(tmp)
        except OSError: pass

def _download_to_file(url, dest, headers=None, min_size=0, expected_sha256=None):
    if not expected_sha256 or not re.fullmatch(r'[0-9a-fA-F]{64}', expected_sha256):
        raise RuntimeError('expected SHA-256 hash is required for download: %s' % url)
    headers=headers or {'User-Agent':'clannad-jp-installer'}
    data=_curl_get(url, headers)
    if data is None:
        # curl が無い場合は urllib でダウンロード（進捗表示付き）
        req=urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=30) as r:
            total=r.getheader('Content-Length')
            try: total=int(total) if total else None
            except Exception: total=None
            if total is not None and total <= 0:
                total=None
            data=bytearray(); read=0; chunk=1024*64
            digest=hashlib.sha256()
            u=_pick_unit(total) if total else 'B'
            while True:
                b=r.read(chunk)
                if not b: break
                data.extend(b); read+=len(b)
                digest.update(b)
                if not total: u=_pick_unit(read or 1)
                if total:
                    pct=min(100, read*100//total)
                    msg=f'  {_fmt_size(read,u)}/{_fmt_size(total,u)} ({pct}%)'
                else:
                    msg=f'  {_fmt_size(read,u)}'
                print(f'\r{msg:<60}', end='', flush=True)
            print()
        digest=digest.hexdigest()
    else:
        digest=hashlib.sha256(data).hexdigest()
    if len(data) < min_size:
        raise RuntimeError('downloaded file too small')
    if digest != expected_sha256.lower():
        raise RuntimeError('SHA-256 mismatch for %s: expected %s, got %s'%(dest,expected_sha256,digest))
    atomic_write(dest, bytes(data))

def _verify_file_sha256(path, expected_sha256, label):
    if not expected_sha256 or not re.fullmatch(r'[0-9a-fA-F]{64}', expected_sha256):
        raise RuntimeError('expected SHA-256 hash is required for %s' % label)
    h=hashlib.sha256()
    with open(path,'rb') as f:
        for chunk in iter(lambda: f.read(1024*1024), b''):
            h.update(chunk)
    actual=h.hexdigest()
    if actual != expected_sha256.lower():
        raise RuntimeError('SHA-256 mismatch for %s: expected %s, got %s'%(label,expected_sha256,actual))

def get_latest_proxy_asset():
    api=f'https://api.github.com/repos/{PROXY_REPO}/releases/latest'
    api_headers={'User-Agent':'clannad-jp-installer','Accept':'application/vnd.github+json'}
    data=_curl_get(api, api_headers, progress=False)
    if data is not None:
        rel=json.loads(data)
    else:
        req=urllib.request.Request(api, headers=api_headers)
        with urllib.request.urlopen(req, timeout=30) as r:
            rel=json.load(r)
    asset=None
    for a in rel.get('assets',[]):
        if a.get('name')==PROXY_ASSET:
            asset=a; break
    if not asset:
        raise RuntimeError(f'{PROXY_ASSET} not found in latest release of {PROXY_REPO}')
    url=asset.get('browser_download_url')
    digest=asset.get('digest')
    if not url:
        raise RuntimeError(f'{PROXY_ASSET} has no download URL in latest release of {PROXY_REPO}')
    match=re.fullmatch(r'sha256:([0-9a-fA-F]{64})',digest or '')
    if not match:
        raise RuntimeError(f'{PROXY_ASSET} has no valid SHA-256 digest in latest release of {PROXY_REPO}')
    return rel.get('tag_name','?'), url, match.group(1)

def download_latest_proxy(dest):
    tag,url,sha=get_latest_proxy_asset()
    print(f'[proxy] latest {PROXY_REPO} {tag} -> {PROXY_ASSET}')
    _download_to_file(url, dest, headers={'User-Agent':'clannad-jp-installer'}, expected_sha256=sha)
    print('[proxy] SHA-256 verified')

def ensure_proxy(game, proxy_source='latest', proxy_path=None, proxy_sha256=None):
    orig=game/'steam_api_original.dll'; dst=game/'steam_api.dll'
    if not orig.exists():
        if not dst.exists():
            raise RuntimeError('steam_api.dll not found in game folder')
        shutil.copy2(dst, orig)
        print('[proxy] backup steam_api.dll -> steam_api_original.dll')
    if proxy_source=='latest':
        with tempfile.TemporaryDirectory() as td:
            tmp=Path(td)/PROXY_ASSET
            download_latest_proxy(tmp)
            data=tmp.read_bytes()
        atomic_write(dst, data)
        print(f'[proxy] installed {dst}')
        return
    path=Path(proxy_path) if proxy_path else None
    if proxy_source=='dev':
        path=Path(__file__).resolve().parent/PROXY_ASSET
        if not path.exists():
            raise RuntimeError(f'proxy dll not found: {path} (make でビルドしてください)')
        print('[proxy] using development build (SHA-256 check skipped)')
        shutil.copy2(path, dst)
        print(f'[proxy] installed {path} -> {dst}')
        return
    if proxy_source=='local':
        path=Path(__file__).resolve().parent/PROXY_ASSET
    if not path or not path.exists():
        raise RuntimeError(f'proxy dll not found: {path}')
    expected=proxy_sha256
    if not expected:
        tag,_,expected=get_latest_proxy_asset()
        print(f'[proxy] verifying local file against latest release {PROXY_REPO} {tag}')
    _verify_file_sha256(path, expected, str(path))
    print('[proxy] SHA-256 verified')
    shutil.copy2(path, dst)
    print(f'[proxy] installed {path} -> {dst}')

def download_font(dest):
    print(f'[font] downloading {FONT_NAME}')
    _download_to_file(FONT_URL, dest, headers={'User-Agent':'clannad-jp-installer'}, min_size=1024*1024, expected_sha256=FONT_SHA256)
    print('[font] SHA-256 verified')

_font_path_cache=None
def ensure_font(game):
    global _font_path_cache
    if _font_path_cache is not None and _font_path_cache.exists():
        return _font_path_cache
    for d in [game/'dat_jp', game/'dat']:
        existing = d/FONT_NAME
        if existing.exists() and existing.stat().st_size > 1024*1024:
            try:
                _verify_file_sha256(existing, FONT_SHA256, str(existing))
            except Exception as e:
                print(f'[font] existing font rejected ({e}), re-downloading')
                continue
            fdir = Path(tempfile.mkdtemp(prefix='clannad_font_'))
            atexit.register(shutil.rmtree, fdir, True)
            fpath = fdir/FONT_NAME
            shutil.copy2(existing, fpath)
            _font_path_cache = fpath
            print(f'[font] using existing verified {existing}')
            return fpath
    with tempfile.TemporaryDirectory() as td:
        tmp=Path(td)/FONT_NAME
        download_font(tmp)
        data=tmp.read_bytes()
    for d in [game/'dat_jp', game/'dat']:
        atomic_write(d/FONT_NAME, data)
    # UI描画用のフォントは一時ディレクトリに置き、終了時に削除する（カレントディレクトリには残さない）
    fdir=Path(tempfile.mkdtemp(prefix='clannad_font_'))
    atexit.register(shutil.rmtree, fdir, True)
    fpath=fdir/FONT_NAME
    atomic_write(fpath, data)
    _font_path_cache=fpath
    print(f'[font] installed {FONT_NAME}')
    return fpath

# -------------------- movie (OP) replacement --------------------
OP_YOUTUBE_URL = 'https://www.youtube.com/watch?v=tCV7yyImQFk'

def _find_ffmpeg():
    """Find ffmpeg binary: prefer imageio_ffmpeg package, fall back to PATH."""
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except ImportError:
        pass
    return shutil.which('ffmpeg')

def _find_ffprobe():
    """Find ffprobe binary: check next to imageio_ffmpeg's ffmpeg, then PATH."""
    try:
        import imageio_ffmpeg
        ffmpeg_path = imageio_ffmpeg.get_ffmpeg_exe()
        candidate = Path(ffmpeg_path).parent / ('ffprobe' + ('.exe' if sys.platform == 'win32' else ''))
        if candidate.is_file():
            return str(candidate)
    except ImportError:
        pass
    return shutil.which('ffprobe')

def _download_youtube(url, output_path, ffmpeg):
    """Download video: prefer yt_dlp library, fall back to yt-dlp CLI."""
    # Try Python library first
    try:
        import yt_dlp
        ydl_opts = {
            'format': 'bestvideo[height<=720]+bestaudio/best[height<=720]',
            'merge_output_format': 'mkv',
            'ffmpeg_location': ffmpeg,
            'outtmpl': str(output_path),
            'quiet': False,
            'source_address': '0.0.0.0',  # --force-ipv4 相当(IPv4のみで接続)
        }
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            ydl.download([url])
        return True
    except ImportError:
        pass
    # Fall back to CLI
    yt_dlp_bin = shutil.which('yt-dlp')
    if not yt_dlp_bin:
        return None  # not available at all
    r = subprocess.run([yt_dlp_bin,
                        '--force-ipv4',
                        '--ffmpeg-location', ffmpeg,
                        '-f', 'bestvideo[height<=720]+bestaudio/best[height<=720]',
                        '--merge-output-format', 'mkv',
                        '-o', str(output_path), url])
    return r.returncode == 0

def _has_ytdlp():
    """Check if yt-dlp is available (library or CLI)."""
    try:
        import yt_dlp  # noqa: F401
        return True
    except ImportError:
        pass
    return shutil.which('yt-dlp') is not None

def ensure_movie(game):
    """Download OP movie from YouTube and convert to WMV for mov_jp/."""
    mov_jp = game / 'mov_jp'
    op00 = mov_jp / 'OP00.wmv'
    op00_high = mov_jp / 'OP00_HIGH.wmv'
    if op00.exists() and op00_high.exists():
        print('[mov] OP00.wmv / OP00_HIGH.wmv already exist, skipping')
        return
    # --- check tools ---
    has_yt = _has_ytdlp()
    ffmpeg = _find_ffmpeg()
    if not has_yt or not ffmpeg:
        missing = []
        if not has_yt: missing.append('yt-dlp')
        if not ffmpeg: missing.append('ffmpeg')
        print(f'[mov] WARNING: {", ".join(missing)} not found, skipping OP movie replacement')
        if not has_yt:
            print('[mov]   pip install yt-dlp')
        if not ffmpeg:
            print('[mov]   pip install imageio-ffmpeg  (or install ffmpeg to PATH)')
        return
    mov_jp.mkdir(exist_ok=True)
    # --- get original resolution for reference ---
    orig_mov = game / 'mov' / 'OP00.wmv'
    orig_w, orig_h = 1280, 960  # defaults matching Steam CLANNAD
    ffprobe = _find_ffprobe()
    if orig_mov.exists() and ffprobe:
        try:
            probe = subprocess.run(
                [ffprobe,
                 '-v', 'error', '-select_streams', 'v:0',
                 '-show_entries', 'stream=width,height', '-of', 'csv=p=0',
                 str(orig_mov)],
                capture_output=True, text=True, timeout=10)
            if probe.returncode == 0 and ',' in probe.stdout.strip():
                parts = probe.stdout.strip().split(',')
                orig_w, orig_h = int(parts[0]), int(parts[1])
        except Exception:
            pass
    # --- download from YouTube ---
    tmp_dl = mov_jp / '.dl_tmp.mkv'
    if not tmp_dl.exists():
        print('[mov] downloading OP movie from YouTube...')
        result = _download_youtube(OP_YOUTUBE_URL, tmp_dl, ffmpeg)
        if not result:
            print('[mov] WARNING: download failed')
            if tmp_dl.exists(): tmp_dl.unlink()
            if mov_jp.exists() and not any(mov_jp.iterdir()):
                mov_jp.rmdir()
            return
    # --- convert to WMV (standard + high quality) ---
    vf = f'scale={orig_w}:{orig_h}:force_original_aspect_ratio=decrease,pad={orig_w}:{orig_h}:(ow-iw)/2:(oh-ih)/2'
    for out_path, vbitrate, label in [
        (op00, '5000k', 'OP00.wmv'),
        (op00_high, '8000k', 'OP00_HIGH.wmv'),
    ]:
        if out_path.exists():
            continue
        print(f'[mov] converting to {label} (vbr={vbitrate})...')
        tmp_out = out_path.with_suffix('.tmp.wmv')
        enc_cmd = [ffmpeg, '-y', '-i', str(tmp_dl),
                   '-vf', vf,
                   '-c:v', 'wmv2', '-b:v', vbitrate,
                   '-c:a', 'wmav2', '-b:a', '192k', '-ar', '48000', '-ac', '2',
                   '-r', '29.97',
                   '-f', 'asf',
                   str(tmp_out)]
        r = subprocess.run(enc_cmd)
        if r.returncode != 0:
            print(f'[mov] WARNING: ffmpeg conversion failed for {label}')
            if tmp_out.exists(): tmp_out.unlink()
            continue
        tmp_out.rename(out_path)
        print(f'[mov] {label} -> {out_path} ({out_path.stat().st_size/(1024*1024):.1f} MB)')
    # --- cleanup temp download ---
    if tmp_dl.exists():
        tmp_dl.unlink()
    # If either WMV is missing, remove mov_jp/ so proxy falls back to mov/
    if not op00.exists() or not op00_high.exists():
        print('[mov] WARNING: conversion incomplete, removing mov_jp/ to fall back to original')
        shutil.rmtree(mov_jp, ignore_errors=True)
        return
    print('[mov] done')

# -------------------- g00 UI rendering (integrated from make_jp_ui.py) --------------------

def resolve_text(game, it):
    if 'db' not in it: return it
    r=it['db']
    if isinstance(r,str):
        name,row=r.rsplit(':',1); row=int(row)
    else:
        name,row=r
    p=game/'dat'/name
    if not p.exists(): return it
    try:
        is_utf,blob=decrypt_dbs(p); d=Dbs(blob,is_utf)
        if 0 not in d.data_index: return it
        ci=d.data_index.index(0)
        if not 1<=row<=len(d.rows): return it
        v=d.rows[row-1][ci]
        if isinstance(v,str) and v:
            r=dict(it); r['text']=v
            return r
    except Exception:
        pass
    return it

UI_SPEC = {
"files": [
{"name":"_system_config_ZH","items":[{"box":[10,8,130,32],"db":"text20.dbs:75","size":16,"align":"center"}]},
{"name":"_system_config_base_ZH","items":[
 {"box":[140,38,246,70],"db":"text20.dbs:75","size":24,"align":"center"},
 {"box":[142,123,250,146],"db":"text20.dbs:77","size":20,"maxw":130},
 {"box":[142,247,250,268],"db":"text20.dbs:86","size":20,"maxw":130},
 {"box":[142,370,250,391],"db":"text20.dbs:147","size":20,"maxw":130},
 {"box":[142,495,250,516],"db":"text20.dbs:113","size":20,"maxw":130},
 {"box":[667,123,770,146],"db":"text20.dbs:116","size":20,"maxw":140},
 {"box":[667,553,770,577],"db":"text20.dbs:106","size":20,"maxw":140},
 {"box":[168,168,236,198],"db":"text22.dbs:106","size":20,"maxw":150},
 {"box":[328,168,450,198],"db":"text20.dbs:78","size":20,"maxw":250,"dx":-25},
 {"box":[168,296,236,326],"db":"text22.dbs:165","size":20},
 {"box":[328,296,386,326],"db":"text22.dbs:166","size":20},
 {"box":[488,296,596,326],"db":"text20.dbs:114","size":20,"maxw":115},
 {"box":[168,419,236,449],"db":"text22.dbs:165","size":20},
 {"box":[328,419,386,449],"db":"text22.dbs:166","size":20},
 {"box":[488,419,596,449],"db":"text20.dbs:114","size":20,"maxw":115},
 {"box":[150,520,184,543],"db":"text22.dbs:165","size":14},
 {"box":[566,520,598,543],"db":"text22.dbs:166","size":14,"align":"right"},
 {"box":[670,582,708,606],"text":"減","size":14},
 {"box":[1088,582,1126,606],"text":"増","size":14,"align":"right"},
 {"box":[704,168,1110,199],"text":"日付ウィンドウを表示する","size":20},
 {"box":[704,219,1110,249],"db":"text22.dbs:267","size":20},
 {"box":[704,271,1110,301],"db":"text20.dbs:120","size":20},
 {"box":[704,312,1110,362],"lines":["本プログラムの動作を遅くして、","他のプログラムがスムーズに動作するようにする。"],"size":16,"line_gap":20,"cy_base":327},
 {"box":[704,376,1110,406],"db":"text20.dbs:119","size":20},
 {"box":[704,429,1110,459],"db":"text22.dbs:263","size":20}
]},
{"name":"_system_all_reset_ZH","items":[{"box":[5,8,135,32],"db":"text20.dbs:51","size":16,"align":"center","maxw":120,"bgfile":"_system_return_ZH","bgx":[124,130]}]},
{"name":"_system_button_cgmode_ZH","items":[{"box":[10,8,130,32],"db":"text20.dbs:152","size":16,"align":"center"}]},
{"name":"_system_button_musicmode_ZH","items":[{"box":[10,8,130,32],"db":"text20.dbs:155","size":16,"align":"center"}]},
{"name":"_system_button_no_ZH","items":[{"box":[10,8,130,32],"db":"text20.dbs:15","size":16,"align":"center"}]},
{"name":"_system_button_yes_ZH","items":[{"box":[10,8,130,32],"db":"text20.dbs:14","size":16,"align":"center"}]},
{"name":"_system_display_ZH","items":[{"box":[10,8,130,32],"db":"text22.dbs:103","size":16,"align":"center"}]},
{"name":"_system_font_ZH","items":[{"box":[10,8,130,32],"db":"text20.dbs:102","size":16,"align":"center"}]},
{"name":"_system_font_reset_ZH","items":[{"box":[10,8,130,32],"text":"フォント初期化","size":16,"align":"center"}]},
{"name":"_system_load_btn_ZH","items":[{"box":[10,8,130,32],"db":"text20.dbs:127","size":16,"align":"center"}]},
{"name":"_system_movie_ZH","items":[{"box":[5,8,135,32],"db":"text20.dbs:104","size":16,"align":"center","maxw":120,"bgfile":"_system_return_ZH","bgx":[124,130]}]},
{"name":"_system_return_ZH","items":[{"box":[10,8,130,32],"db":"text20.dbs:162","size":16,"align":"center"}]},
{"name":"_system_save_btn_ZH","items":[{"box":[10,8,130,32],"db":"text20.dbs:126","size":16,"align":"center"}]},
{"name":"_system_sound_ZH","items":[{"box":[10,8,130,32],"db":"text22.dbs:177","size":16,"align":"center"}]},
{"name":"_system_sound__ZH","items":[{"box":[10,8,130,32],"db":"text22.dbs:177","size":16,"align":"center"}]},
{"name":"_system_voice_ZH","items":[{"box":[10,8,130,32],"db":"text22.dbs:239","size":16,"align":"center","maxw":128}]},
{"name":"_system_rmenu_auto_ZH","items":[{"box":[20,8,280,42],"db":"text20.dbs:147","size":20,"align":"center"}]},
{"name":"_system_rmenu_cancel_ZH","items":[{"box":[20,8,280,42],"db":"text20.dbs:52","size":20,"align":"center"}]},
{"name":"_system_rmenu_config_ZH","items":[{"box":[20,8,280,42],"db":"text20.dbs:75","size":20,"align":"center"}]},
{"name":"_system_rmenu_load_ZH","items":[{"box":[20,8,280,42],"db":"text20.dbs:127","size":20,"align":"center"}]},
{"name":"_system_rmenu_return_ZH","items":[{"box":[20,8,280,42],"db":"text20.dbs:134","size":20,"align":"center"}]},
{"name":"_system_rmenu_save_ZH","items":[{"box":[20,8,280,42],"db":"text20.dbs:126","size":20,"align":"center"}]},
{"name":"_system_rmenu_select_ZH","items":[{"box":[20,8,280,42],"db":"text20.dbs:129","size":20,"align":"center"}]},
{"name":"_system_rmenu_skip_ZH","items":[{"box":[20,8,280,42],"db":"text20.dbs:123","size":20,"align":"center"}]},
{"name":"_system_cgmode_base_ZH","items":[{"box":[56,28,172,64],"db":"text20.dbs:152","size":22,"align":"center"},{"box":[218,44,342,76],"db":"text20.dbs:151","size":22}]},
{"name":"_system_load_base_ZH","items":[{"box":[56,28,172,64],"db":"text20.dbs:127","size":22,"align":"center"}]},
{"name":"_system_save_base_ZH","items":[{"box":[56,28,172,64],"db":"text20.dbs:126","size":22,"align":"center"}]},
{"name":"_system_musicmode_base_ZH","items":[{"box":[56,28,172,64],"db":"text20.dbs:155","size":22,"align":"center"}]},
{"name":"_system_sound_base_ZH","items":[
 {"box":[140,38,246,70],"db":"text22.dbs:177","size":24,"align":"center"},
 {"box":[142,123,250,146],"db":"text22.dbs:90","size":20,"maxw":130},
 {"box":[180,184,330,210],"db":"text22.dbs:184","size":18,"maxw":140},
 {"box":[180,403,264,429],"db":"text20.dbs:96","size":18,"maxw":140},
 {"box":[180,549,330,575],"db":"text20.dbs:94","size":18,"maxw":140},
 {"box":[180,622,330,648],"db":"text20.dbs:95","size":18,"maxw":140},
 {"box":[180,695,330,721],"db":"text22.dbs:189","size":18,"maxw":140},
 {"box":[410,330,600,356],"db":"text22.dbs:196","size":18,"maxw":170},
 {"box":[410,476,760,502],"db":"text22.dbs:266","size":18,"maxw":330},
 {"box":[1046,184,1110,210],"text":"消音","size":18},{"box":[1046,257,1110,283],"text":"消音","size":18},
 {"box":[1046,403,1110,429],"text":"消音","size":18},{"box":[1046,549,1110,575],"text":"消音","size":18},
 {"box":[1046,622,1110,648],"text":"消音","size":18},{"box":[1046,695,1110,721],"text":"消音","size":18}
]},
{"name":"_system_voice_base_ZH","items":[{"box":[140,38,246,70],"db":"text22.dbs:239","size":22,"align":"center","maxw":132},{"box":[142,123,250,146],"db":"text20.dbs:98","size":18,"maxw":125}]},
{"name":"_system_dialog_base_ZH","items":[
 {"cuts":[0],"box":[20,62,503,102],"db":"text20.dbs:135","size":26,"align":"center","maxw":470},
 {"cuts":[1],"box":[20,62,503,102],"db":"text20.dbs:35","size":26,"align":"center","maxw":470},
 {"cuts":[2,4],"box":[20,62,503,102],"db":"text20.dbs:36","size":26,"align":"center","maxw":470},
 {"cuts":[3],"box":[20,62,503,102],"db":"text20.dbs:138","size":26,"align":"center","maxw":470},
 {"cuts":[0,1,2,3,4],"box":[118,196,503,228],"db":"text20.dbs:671","size":18,"maxw":380},
 {"cuts":[6],"box":[20,29,503,59],"text":"渚シナリオのプレイデータは","size":19,"align":"center","maxw":480},
 {"cuts":[6],"box":[20,66,503,96],"text":"【ＡＦＴＥＲ ＳＴＯＲＹ】の開始時に","size":19,"align":"center","maxw":480},
 {"cuts":[6],"box":[20,103,503,133],"text":"引き継がれます。今回のプレイデータを保存しますか？","size":19,"align":"center","maxw":480},
 {"cuts":[7],"box":[20,63,503,99],"db":"text20.dbs:16","size":26,"align":"center","maxw":470},
 {"cuts":[8],"box":[20,63,503,99],"db":"text20.dbs:17","size":26,"align":"center","maxw":470}
]},
{"name":"_system_saveload_none_ZH","items":[
 {"cuts":[0],"box":[140,140,340,192],"db":"text22.dbs:43","size":26,"align":"center","absdiff":True,"shadow":[2,2,[20,70,120]]},
 {"cuts":[1],"box":[140,140,340,192],"db":"text22.dbs:51","size":26,"align":"center","absdiff":True,"shadow":[2,2,[90,30,30]]}
]},
{"name":"_system_vo_fuko_ZH","items":[{"style":"vo","box":[96,10,158,50],"db":"text23.dbs:219","size":19,"maxw":62,"ow":2,"cw":0,"bold":False,"bgfile":"_system_vo_nagisa_ZH"}]},
{"name":"_system_vo_kappei_ZH","items":[{"style":"vo","box":[90,10,158,50],"db":"text23.dbs:155","size":19,"maxw":62,"ow":2,"cw":0,"bold":False,"bgfile":"_system_vo_nagisa_ZH"}]},
{"name":"_system_vo_yukine_ZH","items":[{"style":"vo","box":[90,10,158,50],"text":"有紀寧","size":17,"maxw":62,"ow":2,"cw":0,"bold":False,"bgfile":"_system_vo_nagisa_ZH"}]},
{"name":"_system_vo_sonota_ZH","items":[{"style":"vo","box":[96,10,158,50],"db":"text22.dbs:96","size":17,"maxw":62,"ow":2,"cw":0,"bold":False,"bgfile":"_system_vo_nagisa_ZH"}]},
{"name":"_system_vo_botan_ZH","items":[{"style":"vo","box":[105,12,154,46],"db":"text20.dbs:417","size":17,"maxw":52,"cx":129,"ow":2,"cw":0,"bold":False,"bgfile":"_system_vo_nagisa_ZH"}]},
{"name":"_system_vo_kotomi_ZH","items":[{"style":"vo","box":[90,10,158,50],"db":"text23.dbs:78","size":17,"maxw":62,"ow":2,"cw":0,"bold":False,"bgfile":"_system_vo_nagisa_ZH"}]},
{"name":"_system_vo_naouyuki_ZH","items":[{"style":"vo","box":[96,10,158,50],"db":"text23.dbs:18","size":19,"maxw":62,"ow":2,"cw":0,"bold":False,"bgfile":"_system_vo_nagisa_ZH"}]},
{"name":"_system_smenu_04_ZH","items":[{"box":[20,8,450,42],"db":"text20.dbs:169","size":20,"align":"center","maxw":430}]},
{"name":"_system_smenu_06_ZH","items":[{"box":[20,8,450,42],"db":"text20.dbs:171","size":20,"align":"center","maxw":430}]},
{"name":"_system_smenu_07_ZH","items":[{"box":[20,8,450,42],"db":"text20.dbs:172","size":20,"align":"center","maxw":430}]},
{"name":"_system_smenu_10_ZH","items":[{"box":[20,8,450,42],"db":"text20.dbs:175","size":20,"align":"center","maxw":430}]},
{"name":"_system_smenu_11_ZH","items":[{"box":[20,8,450,42],"db":"text20.dbs:176","size":20,"align":"center","maxw":430}]},
{"name":"_system_smenu_12_ZH","items":[{"box":[20,8,450,42],"db":"text20.dbs:177","size":20,"align":"center","maxw":430}]},
{"name":"_system_smenu_13_ZH","items":[{"box":[20,8,450,42],"db":"text20.dbs:178","size":20,"align":"center","maxw":430}]},
{"name":"_system_smenu_14_ZH","items":[{"box":[20,8,450,42],"db":"text20.dbs:179","size":20,"align":"center","maxw":430}]},
{"name":"_system_smenu_15_ZH","items":[{"box":[20,8,450,42],"db":"text20.dbs:180","size":20,"align":"center","maxw":430}]},
{"name":"_system_smenu_16_ZH","items":[{"box":[20,8,450,42],"db":"text20.dbs:181","size":20,"align":"center","maxw":430}]},
{"name":"_system_smenu_17_ZH","items":[{"box":[20,8,450,42],"db":"text20.dbs:182","size":20,"align":"center","maxw":430}]},
{"name":"_system_smenu_18_ZH","items":[{"box":[20,8,450,42],"db":"text20.dbs:183","size":20,"align":"center","maxw":430}]},
{"name":"_system_smenu_19_ZH","items":[{"box":[20,8,450,42],"db":"text20.dbs:184","size":20,"align":"center","maxw":430}]},
{"name":"_system_smenu_20_ZH","items":[{"box":[20,8,450,42],"db":"text20.dbs:185","size":20,"align":"center","maxw":430}]},
{"name":"_system_smenu_21_ZH","items":[{"box":[20,8,450,42],"db":"text20.dbs:186","size":20,"align":"center","maxw":430}]},
{"name":"_system_smenu_22_ZH","items":[{"box":[20,8,450,42],"db":"text20.dbs:187","size":20,"align":"center","maxw":430}]},
{"name":"_system_smenu_23_ZH","items":[{"box":[20,8,450,42],"db":"text20.dbs:188","size":20,"align":"center","maxw":430}]},
{"name":"_system_smenu_24_ZH","items":[{"box":[20,8,450,42],"db":"text20.dbs:189","size":20,"align":"center","maxw":430}]},
{"name":"_system_smenu_28_ZH","items":[{"box":[20,8,450,42],"db":"text20.dbs:193","size":20,"align":"center","maxw":430}]},
{"name":"_system_smenu_29_ZH","items":[{"box":[20,8,450,42],"db":"text20.dbs:194","size":20,"align":"center","maxw":430}]},
{"name":"_system_smenu_30_ZH","items":[{"box":[20,8,450,42],"db":"text20.dbs:195","size":20,"align":"center","maxw":430}]},
{"name":"_system_smenu_31_ZH","items":[{"box":[20,8,450,42],"db":"text20.dbs:196","size":20,"align":"center","maxw":430}]},
{"name":"_system_smenu_32_ZH","items":[{"box":[20,8,450,42],"db":"text20.dbs:197","size":20,"align":"center","maxw":430}]},
{"name":"_system_smenu_33_ZH","items":[{"box":[20,8,450,42],"db":"text20.dbs:198","size":20,"align":"center","maxw":430}]},
{"name":"_system_smenu_34_ZH","items":[{"box":[20,8,450,42],"db":"text20.dbs:199","size":20,"align":"center","maxw":430}]},
{"name":"_system_smenu_35_ZH","items":[{"box":[20,8,450,42],"db":"text20.dbs:200","size":20,"align":"center","maxw":430}]},
{"name":"_system_smenu_36_ZH","items":[{"box":[20,8,450,42],"db":"text20.dbs:201","size":20,"align":"center","maxw":430}]},
{"name":"_system_smenu_37_ZH","items":[{"box":[20,8,450,42],"db":"text20.dbs:202","size":20,"align":"center","maxw":430}]},
{"name":"_system_smenu_38_ZH","items":[{"box":[20,8,450,42],"db":"text20.dbs:203","size":20,"align":"center","maxw":430}]},
{"name":"_system_smenu_39_ZH","items":[{"box":[20,8,450,42],"db":"text20.dbs:204","size":20,"align":"center","maxw":430}]},
{"name":"_system_smenu_40_ZH","items":[{"box":[20,8,450,42],"db":"text20.dbs:205","size":20,"align":"center","maxw":430}]},
{"name":"_system_smenu_42_ZH","items":[{"box":[20,8,450,42],"db":"text20.dbs:207","size":20,"align":"center","maxw":430}]},
{"name":"_system_smenu_43_ZH","items":[{"box":[20,8,450,42],"db":"text20.dbs:208","size":20,"align":"center","maxw":430}]},
{"name":"_system_smenu_45_ZH","items":[{"box":[20,8,450,42],"db":"text20.dbs:210","size":20,"align":"center","maxw":430}]}
]}

class G00Type2:
    def __init__(self, raw):
        self.raw=raw
        n=struct.unpack_from('I',raw,5)[0]
        self.off=9+n*24
        arc,_org=struct.unpack_from('II',raw,self.off)
        self.debuf=bytearray(lzss_decompress(raw[self.off:self.off+arc], tolerant=True))
        d=self.debuf; entries=struct.unpack_from('I',d,0)[0]; self.cuts={}
        for i in range(min(n,entries)):
            p_off,p_size=struct.unpack_from('II',d,4+i*8)
            if p_off==0 or p_size==0 or p_off>=len(d): continue
            dw,dh=struct.unpack_from('ii',d,p_off+0x0C)
            cnt=struct.unpack_from('H',d,p_off+2)[0]
            chips,o=[],p_off+116
            for _ in range(cnt):
                cx,cy=struct.unpack_from('HH',d,o); w,h=struct.unpack_from('HH',d,o+6)
                chips.append((o+92,cx,cy,w,h)); o+=92+w*h*4
            if chips and dw>0 and dh>0: self.cuts[i]=(dw,dh,chips)
    def get_image(self,i):
        from PIL import Image
        dw,dh,chips=self.cuts[i]; canvas=bytearray(dw*dh*4)
        for pos,cx,cy,w,h in chips:
            for y in range(h):
                ty=cy+y
                if not 0<=ty<dh: continue
                x0,x1=max(cx,0),min(cx+w,dw)
                if x1<=x0: continue
                s=pos+(y*w+(x0-cx))*4; t=(ty*dw+x0)*4
                canvas[t:t+(x1-x0)*4]=self.debuf[s:s+(x1-x0)*4]
        return Image.frombytes('RGBA',(dw,dh),bytes(canvas),'raw','BGRA')
    def set_image(self,i,img):
        dw,dh,chips=self.cuts[i]; data=img.tobytes('raw','BGRA')
        for pos,cx,cy,w,h in chips:
            for y in range(h):
                ty=cy+y
                if not 0<=ty<dh: continue
                x0,x1=max(cx,0),min(cx+w,dw)
                if x1<=x0: continue
                s=(ty*dw+x0)*4; t=pos+(y*w+(x0-cx))*4
                self.debuf[t:t+(x1-x0)*4]=data[s:s+(x1-x0)*4]
    def build(self):
        body=bytes(self.debuf); comp=lzss_compress(body)
        if lzss_decompress(comp, tolerant=True)!=body: raise RuntimeError('type2 recompress verify failed')
        return self.raw[:self.off]+comp

class G00Type0:
    def __init__(self, raw):
        self.raw=raw; self.w,self.h=struct.unpack_from('HH',raw,1)
        arc=struct.unpack_from('I',raw,5)[0]
        self.bgra=bytearray(lzss32_decompress(raw[5:5+arc]))
        self.cuts={0:(self.w,self.h,None)}
    def get_image(self,i):
        from PIL import Image
        return Image.frombytes('RGBA',(self.w,self.h),bytes(self.bgra),'raw','BGRA')
    def set_image(self,i,img):
        self.bgra=bytearray(img.tobytes('raw','BGRA'))
        self.bgra[3::4]=b'\xff'*(len(self.bgra)//4)
    def build(self):
        bgr=bytearray(len(self.bgra)//4*3)
        bgr[0::3]=self.bgra[0::4]; bgr[1::3]=self.bgra[1::4]; bgr[2::3]=self.bgra[2::4]
        comp=lzss_compress(bytes(bgr), literal_size=3)
        if lzss32_decompress(comp)!=bytes(self.bgra): raise RuntimeError('type0 recompress verify failed')
        return self.raw[:5]+comp

def load_g00(raw):
    if raw[0]==2: return G00Type2(raw)
    if raw[0]==0: return G00Type0(raw)
    raise RuntimeError('unsupported g00 type %d'%raw[0])

_fonts={}
def get_font(path,size):
    from PIL import ImageFont
    k=(str(path),size)
    if k not in _fonts: _fonts[k]=ImageFont.truetype(str(path),size)
    return _fonts[k]

def bg_rows(px,x0,x1,y0,y1,n=6):
    rows={}
    for y in range(y0,y1):
        pts=[px[x,y] for x in range(max(x0,x1-n),x1)]
        rows[y]=tuple(sorted(p[k] for p in pts)[len(pts)//2] for k in range(4))
    return rows
def bg_rows_mode(px,x0,x1,y0,y1):
    rows={}
    for y in range(y0,y1):
        rows[y]=Counter(px[x,y] for x in range(x0,x1)).most_common(1)[0][0]
    return rows
def erase_text(img,mask,box,rows,grow=1,cpx=None):
    from PIL import ImageFilter
    W,H=img.size
    if grow>0: mask=mask.filter(ImageFilter.MaxFilter(2*grow+1))
    mp,px=mask.load(),img.load(); x0,y0,x1,y1=box
    for y in range(y0,y1):
        for x in range(x0,x1):
            if mp[x,y]: px[x,y]=cpx[x,y] if cpx is not None else rows[y]

def auto_color(samples, top=0.3):
    if not samples: return (255,255,255)
    samples=sorted(samples,key=lambda s:s[0],reverse=True)
    core=[c for _,c in samples[:max(5,int(len(samples)*top))]]
    return tuple(sorted(c[k] for c in core)[len(core)//2] for k in range(3))

def auto_stroke(msamples, core, frac=0.4, min_dist=80):
    if not msamples: return None
    mx=max(d for d,_ in msamples)
    cand=[c for d,c in msamples if d>=mx*frac and sum((c[k]-core[k])**2 for k in range(3))>min_dist**2]
    if len(cand)<max(8,len(msamples)//10): return None
    return tuple(sorted(c[k] for c in cand)[len(cand)//2] for k in range(3))

def auto_layers_vo(samples, min_dist=40):
    white=(255,255,255); cnt=Counter(c for _,c in samples)
    if cnt.get(white,0)<5:
        top=[c for c,_ in cnt.most_common(6)]
        white=max(top,key=sum) if top else white
    others=[c for c,_ in cnt.most_common(20) if sum((c[i]-white[i])**2 for i in range(3))>min_dist**2]
    if not others: return white,white,white
    outline=others[0]
    cream=next((c for c in others[1:] if sum((c[i]-outline[i])**2 for i in range(3))>min_dist**2), outline)
    return outline,cream,white

def _seg_dist(p,a,b):
    ab=[b[i]-a[i] for i in range(3)]; den=sum(v*v for v in ab)
    t=0.0 if den==0 else max(0.0,min(1.0,sum((p[i]-a[i])*ab[i] for i in range(3))/den))
    return sum((p[i]-(a[i]+t*ab[i]))**2 for i in range(3))**0.5

def apply_vo(img,it,fpath,log,refimg):
    from PIL import ImageDraw
    if refimg is None or refimg.size!=img.size: return False
    W,H=img.size; x0,y0,x1,y1=it['box']
    x0,y0,x1,y1=max(0,x0),max(0,y0),min(W,x1),min(H,y1)
    px=img.load(); bx=it.get('bgx',[150,156])
    rows=bg_rows(refimg.load(),bx[0],bx[1],y0,y1); tol=it.get('tol',4); cand={}
    for y in range(y0,y1):
        bg=rows[y]
        for x in range(x0,x1):
            r,g,b,a=px[x,y]
            if max(abs(r-bg[0]),abs(g-bg[1]),abs(b-bg[2]))>tol: cand[(x,y)]=(r,g,b)
    if not cand: return False
    plate=rows[(y0+y1)//2][:3]; ranked=[c for c,_ in Counter(cand.values()).most_common(12)]
    white=(255,255,255); others=[c for c in ranked if c!=white]; outline=others[0] if others else white
    cream=next((c for c in others[1:] if sum((c[i]-outline[i])**2 for i in range(3))>40**2), outline) if others else white
    pal=[plate,outline,cream,white]; segs=[(pal[i],pal[j]) for i in range(4) for j in range(i+1,4)]
    seg_tol=it.get('seg',22)
    mask={p for p,c in cand.items() if min(_seg_dist(c,s0,s1) for s0,s1 in segs)<seg_tol}
    erase=set()
    for (x,y) in mask:
        for ddx in (-1,0,1):
            for ddy in (-1,0,1):
                q=(x+ddx,y+ddy)
                if q in cand: erase.add(q)
    for (x,y) in erase: px[x,y]=rows[y]
    text=it['text']; size=it.get('size',18); ow,cw=it.get('ow',2),it.get('cw',1); maxw=it.get('maxw',60)
    f=get_font(fpath,size)
    while size>9 and f.getlength(text)+2*(ow+cw)>maxw:
        size-=1; f=get_font(fpath,size)
    w=f.getlength(text); bold=1 if it.get('bold',True) else 0
    cx=it.get('cx',128); cy=it.get('cy',30)+it.get('dy',0); x=cx-(w+bold)/2
    d=ImageDraw.Draw(img)
    for sw,col in ((ow+cw,outline),(cw,cream),(0,white)):
        for off in range(bold+1):
            d.text((x+off,cy),text,font=f,fill=col+(255,),anchor='lm',stroke_width=sw,stroke_fill=col+(255,))
    return True

def apply_item(img,it,fpath,log,refimg=None,clean=None):
    from PIL import Image, ImageDraw
    if it.get('style')=='vo': return apply_vo(img,it,fpath,log,refimg)
    W,H=img.size; x0,y0,x1,y1=it['box']
    x0,y0,x1,y1=max(0,x0),max(0,y0),min(W,x1),min(H,y1)
    px=img.load(); bgx=it.get('bgx',[x0,x1]); src_px=refimg.load() if refimg is not None else px
    if it.get('bgmode')=='mode': rows=bg_rows_mode(px,x0,x1,y0,y1)
    else: rows=bg_rows(src_px,bgx[0],bgx[1],y0,y1)
    cpx=clean.load() if (it.get('bgclean') and clean is not None and clean.size==img.size) else None
    if cpx is not None:
        mid_x=(x0+x1)//2; rows={y:cpx[mid_x,y] for y in range(y0,y1)}
    refpx=refimg.load() if (it.get('refdiff') and refimg is not None and refimg.size==img.size) else None
    tol_ref=it.get('tol_ref',30); tol=it.get('tol',30); tol_bb=it.get('tol_bbox',60); absdiff=it.get('absdiff',False)
    mask=Image.new('L',(W,H),0); mp=mask.load(); xs=[]; ys=[]; samples=[]; msamples=[]
    for y in range(y0,y1):
        for x in range(x0,x1):
            r,g,b,a=px[x,y]
            if refpx is not None:
                q=refpx[x,y]
                if abs(r-q[0])+abs(g-q[1])+abs(b-q[2])<=tol_ref: continue
            if cpx is not None:
                c_=cpx[x,y]; d=max(abs(r-c_[0]),abs(g-c_[1]),abs(b-c_[2]))
            else:
                bg=rows[y]; d=(r+g+b)-(bg[0]+bg[1]+bg[2])
                if absdiff: d=abs(d)
            if a>=128 and d>tol:
                mp[x,y]=255; msamples.append((d,(r,g,b)))
                if d>tol_bb: xs.append(x); ys.append(y); samples.append((d,(r,g,b)))
    if not xs: return False
    bx0,bx1,by0,by1=min(xs),max(xs)+1,min(ys),max(ys)+1
    erase_text(img,mask,(x0,y0,x1,y1),rows,it.get('grow',1),cpx)
    lines=it.get('lines')
    text=it.get('text', lines[0] if lines else ''); size=it.get('size') or max(10, round((by1-by0)/0.88)); maxw=it.get('maxw',x1-x0)
    f=get_font(fpath,size)
    while size>9 and (max((f.getlength(l) for l in lines), default=0) if lines else f.getlength(text))>maxw:
        size-=1; f=get_font(fpath,size)
    w=f.getlength(text); align=it.get('align','left')
    if align=='center': x=(bx0+bx1)/2-w/2
    elif align=='right': x=bx1-w
    else: x=bx0
    x+=it.get('dx',0)
    if lines:
        text=lines[0]
        cy=it.get('cy_base',(by0+by1)/2)
        line_gap=it.get('line_gap',round(size*1.15))
        f0=get_font(fpath,size)
        w=max(f0.getlength(l) for l in lines)
        lx=(bx0+bx1)/2-w/2 if align=='center' else (bx1-w if align=='right' else bx0)
        lx+=it.get('dx',0)
        color=tuple(it.get('color') or (255,255,255)); sc0=tuple(it.get('stroke_color') or (40,100,210))+(255,)
        sw0=1 if it.get('stroke')=='auto' else it.get('stroke',0)
        draw=ImageDraw.Draw(img)
        for li,l in enumerate(lines):
            draw.text((lx,cy+li*line_gap),l,font=f0,fill=color+(255,),anchor='lm',stroke_width=sw0,stroke_fill=sc0)
        return True
    cy=(by0+by1)/2+it.get('dy',0)
    color=it.get('color') or (255,255,255); mode_stroke=None; layers3=None
    if color=='auto':
        if cpx is not None:
            layers3=auto_layers_vo(samples); color,mode_stroke=layers3[2],layers3[0]
        else: color=auto_color(samples)
    color=tuple(color); sw=it.get('stroke',0); scs=it.get('stroke_color') or (40,100,210)
    if scs=='auto':
        scs=mode_stroke if cpx is not None else auto_stroke(msamples,color)
        if scs is None: sw,scs=0,(0,0,0)
    if sw=='auto': sw=1
    sc=tuple(scs)+(255,); d=ImageDraw.Draw(img)
    if layers3:
        ow,cw=it.get('ow',2),it.get('cw',1); outline,cream,white=layers3
        for lw,col in ((ow+cw,outline),(cw,cream),(0,white)):
            for off in range(2 if it.get('bold') else 1):
                d.text((x+off,cy),text,font=f,fill=col+(255,),anchor='lm',stroke_width=lw,stroke_fill=col+(255,))
        return True
    sh=it.get('shadow')
    if sh: d.text((x+sh[0],cy+sh[1]),text,font=f,fill=tuple(sh[2])+(255,),anchor='lm')
    d.text((x,cy),text,font=f,fill=color+(255,),anchor='lm',stroke_width=sw,stroke_fill=sc)
    if it.get('bold'): d.text((x+1,cy),text,font=f,fill=color+(255,),anchor='lm',stroke_width=sw,stroke_fill=sc)
    return True

_clean_cache={}
def _src_g00(game,name):
    # prefer original CN from g00_cn if exists else g00
    p=game/'g00_cn'/(name+'.g00')
    if p.exists(): return p
    return game/'g00'/(name+'.g00')

def get_ref_img(game,it,c):
    n=it.get('bgfile')
    if not n: return None
    p=game/'g00_cn'/(n+'.g00')
    if not p.exists(): p=game/'g00'/(n+'.g00')
    if not p.exists(): return None
    o=load_g00(p.read_bytes())
    return o.get_image(c if c in o.cuts else 0)

def get_clean_img(game,it,c,size,log):
    pre=it.get('bgclean')
    if not pre: return None
    key=(pre,c,size)
    if key in _clean_cache: return _clean_cache[key]
    base=game/'g00_cn' if (game/'g00_cn').exists() else game/'g00'
    ims=[]
    for p in sorted(base.glob(pre+'*_ZH.g00')):
        try: o=load_g00(p.read_bytes())
        except Exception: continue
        if c in o.cuts:
            im=o.get_image(c)
            if im.size==size: ims.append(im)
    if len(ims)<3:
        _clean_cache[key]=None
    else:
        from PIL import Image
        pxs=[im.load() for im in ims]; out=Image.new('RGBA',size); op=out.load()
        for yy in range(size[1]):
            for xx in range(size[0]):
                op[xx,yy]=Counter(q[xx,yy] for q in pxs).most_common(1)[0][0]
        _clean_cache[key]=out
    return _clean_cache[key]

def process_ui_file(ent, game, out_dir, fpath, log):
    name=ent['name']; src=_src_g00(game,name)
    if not src.exists():
        log(f'  [ui] {name}: source missing'); return False
    dst=out_dir/(name+'.g00')
    try:
        obj=load_g00(src.read_bytes())
    except Exception as e:
        log(f'  [ui] {name}: load failed {e}'); return False
    cuts=ent.get('cuts') or sorted(obj.cuts.keys())
    changed=False
    for c in cuts:
        if c not in obj.cuts: continue
        img=obj.get_image(c); ok=False
        for raw in ent['items']:
            if c not in raw.get('cuts',[c]): continue
            it=resolve_text(game,raw)
            if it.get('lines'):
                it=dict(it); it['lines']=[resolve_text(game,l)['text'] if isinstance(l,dict) else l for l in it['lines']]
            try:
                if apply_item(img,it,fpath,log,get_ref_img(game,it,c),get_clean_img(game,it,c,img.size,log)): ok=True
            except Exception as e:
                log(f'  [ui] {name} cut{c} err {e}')
        if ok:
            obj.set_image(c,img); changed=True
    if not changed: return False
    try:
        data=obj.build()
        atomic_write(dst,data)
        log(f'  [ui] {name}: written')
        return True
    except Exception as e:
        log(f'  [ui] {name}: build failed {e}'); return False

def apply_ui(game, font_path):
    out_dir=game/'g00_jp'; out_dir.mkdir(exist_ok=True)
    def log(m): print(m)
    localized={ent['name']+'.g00' for ent in UI_SPEC['files']}
    updated=0
    for ent in UI_SPEC['files']:
        if process_ui_file(ent,game,out_dir,font_path,log): updated+=1
    # keep non-localized *_ZH.g00 in sync with source (step 3 placed baselines, but refresh here too)
    src_dir=game/'g00_cn' if (game/'g00_cn').exists() else game/'g00'
    synced=0
    for p in src_dir.glob('_system_*_ZH.g00'):
        if p.name in localized: continue
        dst=out_dir/p.name
        if atomic_write(dst,p.read_bytes()): synced+=1
    log(f'[ui] targets={len(UI_SPEC["files"])} updated={updated} synced_others={synced}')

# -------------------- main --------------------
def main():
    ap=argparse.ArgumentParser()
    ap.add_argument('game', nargs='?', type=Path, default=DEFAULT_GAME, help='install directory')
    ap.add_argument('--remove', action='store_true', help='remove JP localization and restore original files')
    ap.add_argument('--strict', action='store_true', help='fail immediately if optional steps (UI/movie) fail')
    ap.add_argument('--proxy-source', choices=['latest','local','dev','file'], default='latest',
                    help='proxy dll source: latest GitHub release (default), local ./steam_api.dll (SHA-256 verified against release), dev (local build, no digest check), or explicit file')
    ap.add_argument('--proxy-path', type=Path, help='path to proxy dll when --proxy-source=file')
    ap.add_argument('--proxy-sha256', help='expected SHA-256 for proxy dll (required for --proxy-source=file; optional override for local)')
    a=ap.parse_args(); game=a.game
    if a.proxy_source=='file' and not a.proxy_path:
        ap.error('--proxy-path is required when --proxy-source=file')
    if a.proxy_source=='file' and not a.proxy_sha256:
        ap.error('--proxy-sha256 is required when --proxy-source=file')
    if not (game/'SiglusEngine_Steam.exe').exists():
        raise FileNotFoundError('game not found: %s' % (game/'SiglusEngine_Steam.exe'))
    if a.remove:
        orig=game/'steam_api_original.dll'
        proxy=game/'steam_api.dll'
        if orig.exists():
            atomic_write(proxy, orig.read_bytes())
            try: orig.unlink()
            except Exception: pass
            print('[proxy] restored steam_api.dll')
        elif not proxy.exists():
            print('[proxy] not installed')
        for f in [game/'GameexeJP.dat', game/'SceneJP.pck', game/'dat'/FONT_NAME]:
            if f.exists():
                f.unlink(); print(f'[remove] {f}')
        for d in [game/'dat_jp', game/'g00_jp', game/'mov_jp']:
            if d.exists():
                shutil.rmtree(d); print(f'[remove] {d}/')
        print('[done] JP localization removed')
        return
    if not (game/'GameexeZH.dat').exists():
        raise FileNotFoundError('GameexeZH.dat missing: %s' % (game/'GameexeZH.dat'))
    if not (game/'SceneZH.pck').exists():
        raise FileNotFoundError('SceneZH.pck missing: %s' % (game/'SceneZH.pck'))
    (game/'g00_jp').mkdir(exist_ok=True); (game/'dat_jp').mkdir(exist_ok=True)
    savedata_jp=game/'savedata_jp'
    if not savedata_jp.exists():
        savedata_jp.mkdir()
        print('[savedata_jp] created (日本語版専用の設定・セーブ領域)')
    failed_steps=[]
    # 1 Gameexe
    text=gameexe_unpack(game/'GameexeZH.dat').decode('utf-16-le')
    newt=convert_gameexe_text(text)
    packed=gameexe_pack(newt.encode('utf-16-le'))
    dec_data=_crypt1_xor(_c2(packed[8:], DECRYPT2_T1), CLANNAD_KEY)
    comp,_decomp=struct.unpack('II', dec_data[:8])
    dec=lzss_decompress(dec_data[:8]+dec_data[8:comp], tolerant=True)
    if dec.decode('utf-16-le','strict')!=newt:
        raise RuntimeError('GameexeJP round-trip verification failed')
    atomic_write(game/'GameexeJP.dat', packed)
    print('[GameexeJP.dat] written' if newt!=text else '[GameexeJP.dat] unchanged')
    build_scene_jp(game/'SceneZH.pck',game/'SceneJP.pck',cn2jp=load_cn2jp(game))
    # 2 dbs
    total_c=total_w=0
    for p in sorted((game/'dat').iterdir()):
        if p.suffix.lower()=='.dbs':
            out,ch,w=convert_dbs(p); total_c+=ch; total_w+=w
            data=out if out is not None else p.read_bytes()
            if ch: print(f'[dbs] {p.name} changed={ch} warn={w}')
        else:
            data=p.read_bytes()
        atomic_write(game/'dat_jp'/p.name, data)
    font_path=ensure_font(game)
    print(f'[dbs] total changed={total_c} warn={total_w}')
    # 3 g00 twins / fallback
    files={p.name.lower():p for p in (game/'g00').iterdir() if p.is_file()}
    zh=[p for n,p in files.items() if n.endswith('_zh.g00')]
    tw=twin_n=0
    for z in zh:
        twin=files.get(z.name.lower()[:-len('_zh.g00')]+'.g00')
        src=twin if twin else z
        if twin: twin_n+=1
        atomic_write(game/'g00_jp'/z.name, src.read_bytes())
        tw+=1
    print(f'[g00_jp] placed {tw} *_ZH.g00 (twins={twin_n}, fallback={tw-twin_n})')
    # 3b UI localization integrated
    try:
        apply_ui(game, font_path)
    except Exception as e:
        msg=f'UI localization failed: {e}'
        if a.strict:
            raise RuntimeError(msg) from e
        failed_steps.append(('ui', msg))
        print(f'[ui] WARNING: {msg}')
    # 3c OP movie (YouTube -> WMV)
    try:
        ensure_movie(game)
    except Exception as e:
        msg=f'OP movie processing failed: {e}'
        if a.strict:
            raise RuntimeError(msg) from e
        failed_steps.append(('mov', msg))
        print(f'[mov] WARNING: {msg}')
    # 4 steam_api proxy
    ensure_proxy(game, proxy_source=a.proxy_source, proxy_path=a.proxy_path, proxy_sha256=a.proxy_sha256)
    if failed_steps:
        names=', '.join(name for name,_ in failed_steps)
        print(f'[done] JP localization installed with incomplete optional steps: {names}')
        for name,msg in failed_steps:
            print(f'  - [{name}] {msg}')
        return
    print('done')

if __name__=='__main__':
    main()
