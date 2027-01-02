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
adb shell am start -a android.settings.SETTINGS; sleep 4; adb shell input keyevent KEYCODE_SEARCH; sleep 1; adb shell am start -a android.settings.APP_SEARCH_SETTINGS; sleep 5; shot 6-bubble
adb shell dumpsys accessibility | grep -i "lekhani" | head -5
echo "-- test"; adb logcat -d -s LekhaniTest:*; echo "-- engine"; adb logcat -d -s LekhaniEngine:* | tail -12; echo "-- crashes"; adb logcat -d -b crash | tail -40
adb logcat -d -s LekhaniTest:* | grep -qi "TEXT.*country"
