Drop your local .gguf LLM model files into this folder (subfolders are also supported).

Vision Models (for reading the live screen locally):
- Place the companion projector file (mmproj*.gguf) in the same folder as the model.
- The dashboard automatically pairs them and shows a VISION badge.

Recommended models for an 8 GB VRAM GPU (e.g. RTX 3050):
- Qwen2.5-VL-3B-Instruct (Q4_K_M + mmproj-F16.gguf)   ~2.6 GB VRAM (Vision + Actions)
- Gemma-3-4B-IT (Q4_K_M + mmproj-F16.gguf)            ~3.5 GB VRAM (Vision + Chat)
- Qwen3-4B (Q4_K_M)                                   ~2.9 GB VRAM (Fast Text/Commands)
- Llama-3.2-3B-Instruct (Q4_K_M)                      ~2.2 GB VRAM (Ultra-fast Text)

GPU Runtime (llama-server):
- Install via winget:
    winget install ggml.llamacpp
- Or drop llama-server.exe (CUDA build + DLLs) into:
    <project>\runtime\

Once placed here, open http://127.0.0.1:8765 -> click "Local LLM" -> "Rescan" -> "Load to GPU".
