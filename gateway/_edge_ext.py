import json, io, os
p=r"C:\Users\zuo'yu\AppData\Local\Microsoft\Edge\User Data\Default\Secure Preferences"
with io.open(p, encoding="utf-8-sig") as f: data=json.load(f)
exts=((data.get("extensions") or {}).get("settings") or {})
out=io.open(r"D:\app1\paopao_pet_gateway\logs\_ext_list.txt","w",encoding="utf-8")
for eid,val in exts.items():
    m=val.get("manifest") or {}
    out.write("%s | name=%r | state=%r | path=%r | location=%r\n" % (eid, m.get("name"), val.get("state"), val.get("path"), val.get("location")))
out.close()
print(len(exts))
