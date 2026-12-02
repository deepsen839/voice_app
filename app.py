import os
import re
from typing import Any

import streamlit as st
from deepgram import DeepgramClient
from groq import Groq

# ---------------------------------------------------------------------------
# VoxAI: Deepgram Nova-3 STT -> Groq GPT-OSS-20B -> Deepgram Aura-2 TTS
# Turn-based Streamlit implementation (record -> process -> play response).
# ---------------------------------------------------------------------------

st.set_page_config(
    page_title="VoxAI | Multilingual Voice Assistant",
    page_icon="🎙️",
    layout="wide",
    initial_sidebar_state="expanded",
)

st.markdown(
    """
    <style>
    @import url('https://fonts.googleapis.com/css2?family=DM+Sans:wght@400;500;600;700&family=Space+Grotesk:wght@500;600;700&display=swap');
    :root { --muted:#9ba8c7; --line:#263451; }
    html, body, [class*="css"] { font-family:'DM Sans',sans-serif; }
    .stApp {
      background: radial-gradient(ellipse at 15% 0%, #1d2a4c 0%, #0b1020 42%, #080d19 100%);
      color:#eaf0ff;
    }
    h1,h2,h3 { font-family:'Space Grotesk',sans-serif !important; letter-spacing:-.03em; }
    h1 { font-size:2.5rem !important; }
    .block-container { max-width:1200px; padding-top:2rem; }
    section[data-testid="stSidebar"] { background:#0d1527; border-right:1px solid #263451; }
    div[data-testid="stVerticalBlockBorderWrapper"] {
      background:rgba(17,26,46,.84); border:1px solid var(--line); border-radius:18px;
    }
    .stButton>button { border-radius:12px; min-height:2.8rem; font-weight:700; }
    .stButton>button[kind="primary"] {
      background:linear-gradient(110deg,#6678ee,#9b78ed); color:white; border:0;
    }
    .stTextArea textarea { background:#0b1325; color:#eaf0ff; border:1px solid #30405f; border-radius:12px; }
    .small-note { color:#9ba8c7; font-size:.9rem; }
    .eyebrow {
      display:inline-block; padding:.32rem .7rem; border-radius:999px;
      background:#202d50; color:#c8d2ff; font-size:.76rem; letter-spacing:.04em;
    }
    </style>
    """,
    unsafe_allow_html=True,
)


def get_secret(name: str) -> str:
    """Read a key from Streamlit secrets first, then environment variables."""
    try:
        value = st.secrets.get(name, "")
    except Exception:
        value = ""
    return value or os.getenv(name, "")


def transcribe_with_deepgram(audio_bytes: bytes, api_key: str, language_choice: str):
    """Transcribe a recorded clip using Nova-3."""
    client = DeepgramClient(api_key=api_key)

    # Nova-3 multilingual mode supports code-switching and automatic language
    # identification. For a known single language, use its language code.
    language_codes = {
        "English": "en",
        "Hindi": "hi",
        "Bengali": "bn",
        "Auto / code-switching": "multi",
    }
    response = client.listen.v1.media.transcribe_file(
        request=audio_bytes,
        model="nova-3",
        language=language_codes[language_choice],
        smart_format=True,
        punctuate=True,
        utterances=True,
    )

    alternative = response.results.channels[0].alternatives[0]
    transcript = alternative.transcript or ""
    words = alternative.words or []
    return transcript, words


def ask_groq(messages: list[dict[str, str]], api_key: str, system_prompt: str) -> str:
    """Generate a conversational response using Groq's OpenAI-compatible API."""
    client = Groq(api_key=api_key)

    # Keep the most recent turns to avoid unbounded session context growth.
    recent_messages = messages[-12:]
    response = client.chat.completions.create(
        model="openai/gpt-oss-20b",
        messages=[
            {"role": "system", "content": system_prompt},
            *recent_messages,
        ],
    )
    return response.choices[0].message.content or ""


def synthesize_with_aura2(text: str, api_key: str, voice_model: str) -> bytes:
    """Generate MP3 audio using a Deepgram Aura-2 English voice."""
    client = DeepgramClient(api_key=api_key)
    response = client.speak.v1.audio.generate(
        text=text,
        model=voice_model,
    )
    # Current Deepgram Python SDK yields audio chunks.
    return b"".join(response)


def contains_indic_script(text: str) -> bool:
    """Return True when output contains Devanagari or Bengali script."""
    return bool(re.search(r"[\u0900-\u097F\u0980-\u09FF]", text or ""))


def make_system_prompt(language_choice: str, custom_prompt: str) -> str:
    language_instruction = {
        "English": "Reply in natural English.",
        "Hindi": "Reply in natural Hindi using Devanagari script.",
        "Bengali": "Reply in natural Bengali using Bengali script.",
        "Auto / code-switching": (
            "Reply in the same language as the user's latest message. "
            "If the user mixes English, Hindi, and Bengali, respond naturally "
            "in the same mix and do not translate unless asked."
        ),
    }[language_choice]

    base = (
        "You are VoxAI, a helpful voice assistant. Keep answers clear, friendly, "
        "concise, and natural when spoken aloud. Avoid markdown tables and overly "
        "long lists unless the user asks. " + language_instruction
    )
    if custom_prompt.strip():
        base += "\nAdditional instructions: " + custom_prompt.strip()
    return base


# Sidebar configuration
st.sidebar.markdown("## 🎛️ VoxAI configuration")
deepgram_key = st.sidebar.text_input(
    "Deepgram API key", value=get_secret("DEEPGRAM_API_KEY"), type="password"
)
groq_key = st.sidebar.text_input(
    "Groq API key", value=get_secret("GROQ_API_KEY"), type="password"
)
language_choice = st.sidebar.selectbox(
    "Input language",
    ["Auto / code-switching", "English", "Hindi", "Bengali"],
    index=0,
    help="Auto / code-switching uses Nova-3 multilingual mode.",
)
voice_model = st.sidebar.selectbox(
    "Aura-2 voice (English output)",
    [
        "aura-2-thalia-en",
        "aura-2-asteria-en",
        "aura-2-luna-en",
        "aura-2-orion-en",
    ],
    index=0,
)
custom_prompt = st.sidebar.text_area(
    "Optional assistant instructions",
    "When useful, explain technical topics with a simple example.",
    height=100,
)
st.sidebar.markdown("---")
st.sidebar.caption(
    "API keys are read server-side and are not written to the project files. "
    "Do not commit .env or Streamlit secrets."
)

if "messages" not in st.session_state:
    st.session_state.messages = []
if "last_transcript" not in st.session_state:
    st.session_state.last_transcript = ""
if "last_reply" not in st.session_state:
    st.session_state.last_reply = ""
if "last_audio" not in st.session_state:
    st.session_state.last_audio = None
if "last_words" not in st.session_state:
    st.session_state.last_words = []

# Header and pipeline
st.markdown(
    '<span class="eyebrow">DEEPGRAM NOVA-3 · GROQ GPT-OSS-20B · DEEPGRAM AURA-2</span>',
    unsafe_allow_html=True,
)
st.title("Your voice, understood.")
st.markdown(
    '<p class="small-note">Speak naturally. VoxAI transcribes your message, '
    'thinks with Groq, and responds with a generated voice when Aura-2 supports the language.</p>',
    unsafe_allow_html=True,
)

p1, p2, p3 = st.columns(3)
with p1:
    st.markdown("**01 · Listen**")
    st.caption("Deepgram Nova-3 speech recognition")
with p2:
    st.markdown("**02 · Think**")
    st.caption("Groq · openai/gpt-oss-20b")
with p3:
    st.markdown("**03 · Speak**")
    st.caption("Deepgram Aura-2 text-to-speech")

left, right = st.columns([1.05, 1], gap="large")

with left:
    with st.container(border=True):
        st.subheader("🎙️ Talk to VoxAI")
        st.caption("Record a message, then submit it for a response.")
        recording = st.audio_input("Record your voice", sample_rate=16000)

        if recording:
            st.audio(recording)

        if st.button(
            "Transcribe and ask VoxAI",
            type="primary",
            use_container_width=True,
            disabled=recording is None,
        ):
            if not deepgram_key or not groq_key:
                st.error("Add both Deepgram and Groq API keys in the sidebar.")
            else:
                try:
                    with st.spinner("Nova-3 is transcribing your speech..."):
                        transcript, words = transcribe_with_deepgram(
                            recording.getvalue(), deepgram_key, language_choice
                        )

                    if not transcript.strip():
                        st.warning("No speech was detected. Try recording again.")
                    else:
                        st.session_state.last_transcript = transcript
                        st.session_state.last_words = [
                            {
                                "Word": word.word,
                                "Start (s)": round(word.start, 2),
                                "End (s)": round(word.end, 2),
                                "Confidence": round(word.confidence, 3),
                            }
                            for word in words
                        ]
                        st.session_state.messages.append(
                            {"role": "user", "content": transcript}
                        )

                        system_prompt = make_system_prompt(
                            language_choice, custom_prompt
                        )
                        with st.spinner("Groq GPT-OSS-20B is preparing your answer..."):
                            reply = ask_groq(
                                st.session_state.messages, groq_key, system_prompt
                            )

                        st.session_state.messages.append(
                            {"role": "assistant", "content": reply}
                        )
                        st.session_state.last_reply = reply
                        st.session_state.last_audio = None

                        # Aura-2 currently has no Hindi or Bengali voice models.
                        # Do not synthesize Indic-script text with an English voice.
                        if language_choice == "English" and not contains_indic_script(reply):
                            with st.spinner("Aura-2 is generating speech..."):
                                st.session_state.last_audio = synthesize_with_aura2(
                                    reply, deepgram_key, voice_model
                                )
                        st.rerun()

                except Exception as exc:
                    st.error(f"Voice request failed: {exc}")
                    st.info(
                        "Check API keys, account access, internet connectivity, "
                        "selected model availability, and Deepgram/Groq usage limits."
                    )

        if st.session_state.last_transcript:
            st.markdown("**Latest transcription**")
            st.write(st.session_state.last_transcript)
            if st.session_state.last_words:
                with st.expander("View word-level timestamps"):
                    st.dataframe(
                        st.session_state.last_words,
                        use_container_width=True,
                        hide_index=True,
                    )

with right:
    with st.container(border=True):
        st.subheader("✨ VoxAI response")
        if st.session_state.last_reply:
            st.write(st.session_state.last_reply)
            if st.session_state.last_audio:
                st.audio(st.session_state.last_audio, format="audio/mp3")
                st.download_button(
                    "Download spoken response",
                    data=st.session_state.last_audio,
                    file_name="voxai_response.mp3",
                    mime="audio/mpeg",
                    use_container_width=True,
                )
            else:
                st.info(
                    "Text response is ready. Aura-2 in this configuration does not "
                    "provide Hindi or Bengali voices. English responses can be spoken "
                    "using the selected Aura-2 voice."
                )
        else:
            st.markdown(
                '<p class="small-note">Your assistant response and generated audio '
                'will appear here after you record a message.</p>',
                unsafe_allow_html=True,
            )

with st.container(border=True):
    header_col, button_col = st.columns([3, 1])
    with header_col:
        st.subheader("💬 Conversation")
    with button_col:
        if st.button("Clear conversation", use_container_width=True):
            st.session_state.messages = []
            st.session_state.last_transcript = ""
            st.session_state.last_reply = ""
            st.session_state.last_audio = None
            st.session_state.last_words = []
            st.rerun()

    if st.session_state.messages:
        for message in st.session_state.messages:
            with st.chat_message(message["role"]):
                st.write(message["content"])
    else:
        st.caption("Your conversation will appear here.")

st.caption(
    "VoxAI is a turn-based demo. Audio is sent to Deepgram for transcription "
    "and speech generation; recognized text is sent to Groq for the LLM response."
)
