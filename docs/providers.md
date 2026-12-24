# Providers

[Back to the README](../README.md)

84 are ready to add on the Providers page, where you can search and filter them. Those with free models are marked with a gift icon.

| Kind | Providers |
|---|---|
| Model makers | Anthropic, OpenAI, Google Gemini, DeepSeek, Mistral, xAI, Meta, Moonshot AI, Z.ai, Alibaba Qwen, MiniMax, Xiaomi, StepFun, LongCat, Ant Ling, Cohere, Sarvam AI, Inception, Arcee AI, Poolside, Upstage, Reka, Morph |
| One key for many makers' models | OpenRouter, Vercel AI Gateway, Hugging Face, OpenCode Zen, Kilo, Poe, Requesty, Helicone, LLM Gateway, ZenMux, AIHubMix, AI/ML API, NanoGPT, Eden AI, Cortecs |
| Hosts of open models | Groq, Cerebras, NVIDIA, SambaNova, Together AI, Fireworks, DeepInfra, Nebius, Novita AI, SiliconFlow, Baseten, Friendli, Featherless, Parasail, Chutes, Inference.net, GMI Cloud, io.net, Weights & Biases, ModelScope, Ollama Cloud, Venice, Tinfoil |
| Your cloud account | Amazon Bedrock, Microsoft Azure, Cloudflare, Snowflake Cortex, DigitalOcean, BytePlus ModelArk, Tencent Cloud, Scaleway, OVHcloud, IONOS, Hetzner, Infomaniak, Nscale, Vultr, Crusoe |
| On your computer | Ollama, LM Studio, llama.cpp, vLLM, Jan, Docker Model Runner, LocalAI, KoboldCpp |

Any other service that speaks the OpenAI or Anthropic format works with **Add by address**.

- **Some need one more detail.** Cloudflare asks for your account ID, Azure for your resource name, Snowflake for your account, and Bedrock for its region. Providers with separate international and Chinese accounts ask which one you use, because keys work only where you signed up.
- **The key is tested when you connect.** Some providers show their model list to anyone, so a list alone proves nothing. There modelgear also sends a request with an empty message, which no model can answer, to see whether the key is accepted. If it still cannot tell, it says so.
- **Azure and Snowflake have no usable model list.** Type the name of your deployment or model.

Agents talk to modelgear in the Anthropic format. For providers that use the OpenAI format, modelgear translates messages, tools, images and streams both ways.

Tested with real models so far: OpenRouter, Groq and Ollama. The others are built from their documentation. Their addresses were checked on 23 December 2026 without a working key, so please report problems.

Left out on purpose: services that have closed or are closing (GitHub Models, Hyperbolic, Perplexity's chat API), those that need a short-lived login instead of a key (Google Vertex AI, IBM watsonx, SAP), and coding plans whose rules limit which tools may use them.

## Free allowances

Free models come with limits: Groq gives each model a number of requests a day and tokens a minute, OpenRouter's free models 50 requests a day (20 a minute), Gemini's free tier a daily quota. modelgear keeps count of each, from the limits providers send with every reply and, for OpenRouter, from its key page. A request that would not fit, such as one larger than a model's tokens-a-minute limit or one sent after the day's requests are used up, goes straight to the next model in the group instead of waiting for a refusal. The reason says so: "passed over groq/openai/gpt-oss-120b: its 1,000 requests are used up". 
**Free quota** on the Overview page shows each allowance as a bar, with how much is left, when it is full again, which model answers next in each group, and which are being skipped. OpenRouter's free models share one allowance, so they share one bar. Providers that do not say how much is left, such as Gemini, show as available until they refuse.

The counts are modelgear's best guess between replies. If a provider refuses anyway, its refusal is passed on as usual and the next model is tried.
