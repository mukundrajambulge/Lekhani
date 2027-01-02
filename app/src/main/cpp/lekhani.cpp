// Java <-> transcribe.cpp. All calls come from one worker thread, see Engine.java.
#include <jni.h>
#include <android/log.h>
#include <string>
#include <vector>
#include <transcribe.h>

static transcribe_model *model = nullptr;
static transcribe_session *session = nullptr;
static bool ready = false;

static void note(transcribe_log_level, const char *text, void *) { __android_log_print(ANDROID_LOG_INFO, "LekhaniEngine", "%s", text); }

static jbyteArray bytes(JNIEnv *env, const std::string &s) {  // real UTF-8; NewStringUTF wants something else
    jbyteArray a = env->NewByteArray((jsize) s.size());
    env->SetByteArrayRegion(a, 0, (jsize) s.size(), (const jbyte *) s.data());
    return a;
}

static std::string text(JNIEnv *env, jstring s) {
    const char *c = env->GetStringUTFChars(s, nullptr);
    std::string out(c);
    env->ReleaseStringUTFChars(s, c);
    return out;
}

static void drop() {
    if (session) transcribe_session_free(session);
    if (model) transcribe_model_free(model);
    session = nullptr;
    model = nullptr;
}

extern "C" JNIEXPORT jint JNICALL Java_app_lekhani_Engine_load(JNIEnv *env, jclass, jstring libs, jstring path, jint threads) {
    if (!ready) {
        transcribe_log_set(note, nullptr);
        transcribe_status s = transcribe_init_backends(text(env, libs).c_str());
        if (s != TRANSCRIBE_OK) return s;
        ready = true;
    }
    drop();
    transcribe_model_load_params mp;
    transcribe_model_load_params_init(&mp);
    transcribe_status s = transcribe_model_load_file(text(env, path).c_str(), &mp, &model);
    if (s != TRANSCRIBE_OK) { drop(); return s; }
    transcribe_session_params sp;
    transcribe_session_params_init(&sp);
    sp.n_threads = threads;
    s = transcribe_session_init(model, &sp, &session);
    if (s != TRANSCRIBE_OK) drop();
    return s;
}

// -> first byte 0: then the text; 1: then what went wrong
extern "C" JNIEXPORT jbyteArray JNICALL Java_app_lekhani_Engine_run(JNIEnv *env, jclass, jfloatArray sound, jstring language) {
    if (!session) return bytes(env, std::string(1, 1) + "No speech model");
    std::vector<float> x((size_t) env->GetArrayLength(sound));
    env->GetFloatArrayRegion(sound, 0, (jsize) x.size(), x.data());
    std::string code = text(env, language);
    transcribe_run_params rp;
    transcribe_run_params_init(&rp);
    if (!code.empty()) rp.language = code.c_str();
    transcribe_status s = transcribe_run(session, x.data(), (int) x.size(), &rp);
    if (s != TRANSCRIBE_OK) return bytes(env, std::string(1, 1) + transcribe_status_string(s));
    return bytes(env, std::string(1, 0) + transcribe_full_text(session));
}

extern "C" JNIEXPORT void JNICALL Java_app_lekhani_Engine_unload(JNIEnv *, jclass) { drop(); }
