#!/bin/bash
# Installs the app on a pretend phone, lets the real engine write down a known recording, and takes pictures.
P=app.lekhani.test; D=/sdcard/Android/data/$P/files; A=$P/app.lekhani.MainActivity; mkdir -p shots
shot() { adb exec-out screencap -p > shots/$1.png; echo "picture $1 $(stat -c %s shots/$1.png)"; }
adb install -r Lekhani-test.apk; adb shell pm grant $P android.permission.RECORD_AUDIO; adb shell pm grant $P android.permission.POST_NOTIFICATIONS
adb logcat -c; adb shell am start -W -n $A; sleep 6; shot 1-first
adb shell mkdir -p $D; adb push -q test.gguf $D/test.gguf; adb push -q engine/samples/jfk.wav $D/jfk.wav
adb shell am force-stop $P; adb shell am start -W -n $A --es test_model $D/test.gguf --es test_wav $D/jfk.wav --es test_lang en
for i in $(seq 1 40); do adb logcat -d -s LekhaniTest:* | grep -q "TEXT\|FAILED" && break; sleep 3; done; sleep 2; shot 2-written
adb shell "cp $D/test.gguf $D/flex.gguf; truncate -s 847385024 $D/flex.gguf; ls -l $D"; adb shell am force-stop $P; adb shell am start -W -n $A; sleep 4; shot 3-main
adb shell input swipe 500 1500 500 500; sleep 1; shot 4-lower
adb shell cmd uimode night yes; sleep 3; shot 5-dark; adb shell cmd uimode night no
adb shell settings put secure enabled_accessibility_services $P/app.lekhani.BubbleService; adb shell settings put secure accessibility_enabled 1; sleep 3
# the floating button, in the Contacts app: type a word, dictate behind it
adb shell "printf 'नमस्कार, this is Lekhani.' > $D/say.txt"
where() { adb exec-out uiautomator dump --windows /dev/tty 2>/dev/null > ui.xml; python3 - "$1" <<'P'
import re,sys
t=open('ui.xml',encoding='utf8',errors='replace').read()
for n in re.findall(r'<node [^>]*>',t):
    if re.search(sys.argv[1],n):
        b=list(map(int,re.findall(r'\d+',re.search(r'bounds="([^"]*)"',n)[1]))); print((b[0]+b[2])//2,(b[1]+b[3])//2); break
P
}
adb shell am start -W -a android.intent.action.INSERT -t vnd.android.cursor.dir/contact; sleep 6
F=$(where 'EditText'); echo "text field at $F"; adb shell input tap $F; sleep 2; adb shell input text Asha; sleep 2; shot 6-bubble
# uiautomator would switch our service off for a moment, so the button is found by its colour
button() { adb exec-out screencap > raw; python3 - $1 <<'P'
import struct,sys
d=open('raw','rb').read(); w,h=struct.unpack('<2I',d[:8]); k=len(d)-w*h*4; want=bytes.fromhex(sys.argv[1]); x=w-112
ys=[y for y in range(h) if d[k+(y*w+x)*4:k+(y*w+x)*4+3]==want]
if ys: print(w-63,(ys[0]+ys[-1])//2)
P
}
B=$(button 0B5D57); echo "floating button at $B"; [ -n "$B" ] && adb shell input tap $B; sleep 3; shot 7-listening
B=$(button C2354A); echo "stop at $B"; [ -n "$B" ] && adb shell input tap $B; sleep 5; shot 8-inserted
adb exec-out uiautomator dump /dev/tty | grep -o 'text="[^"]*Lekhani[^"]*"' && echo "INSERTED" || echo "NOT INSERTED"
adb shell dumpsys accessibility | grep -i "lekhani" | head -5
echo "-- test"; adb logcat -d -s LekhaniTest:*; echo "-- engine"; adb logcat -d -s LekhaniEngine:* | tail -12; echo "-- crashes"; adb logcat -d -b crash | tail -40
adb logcat -d -s LekhaniTest:* | grep -qi "TEXT.*country"
