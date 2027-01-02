# Lekhani for Android (early test)

Dictation in Marathi, Hindi, English and mixed speech, working on the phone itself.

- Built by GitHub Actions: `.github/workflows/android.yml`. The newest copy is under Releases, "Android test app".
- The speech model (`flex.gguf`, 847 MB) is not included; the app asks for the file once.
- Speech engine: [transcribe.cpp](https://github.com/handy-computer/transcribe.cpp) 0.6.0, MIT License.
- Speech model: Built with Indic-Transcribe-Flex from Bodhan AI / AI4Bharat (Indic Open Model License v1.0). Base model: Canary-1B-v2 by NVIDIA (CC-BY-4.0).
