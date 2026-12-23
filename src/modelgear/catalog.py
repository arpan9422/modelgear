"""Providers the control page knows, so connecting one needs only a key.

Addresses checked against the live services on 2026-12-23, without keys: each one either listed
its models or asked for a valid key. Any other service that speaks the Anthropic or OpenAI format
can be added by its address.

Left out on purpose: GitHub Models, Perplexity's chat API and Hyperbolic have closed. Google
Vertex AI, IBM watsonx and SAP AI Core need a short-lived login rather than a key. Coding plans
have rules of their own about which tools may use them.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace

from modelgear.config import Provider

# In the order the page shows them.
KINDS = {
    "maker": "Model makers",
    "gateway": "One key for many",
    "host": "Open model hosts",
    "cloud": "Your cloud",
    "local": "This computer",
}


@dataclass(frozen=True)
class Blank:
    """A part of the address that differs for each person, such as an account ID."""

    name: str
    label: str
    hint: str = ""
    pattern: str = r"[A-Za-z0-9][A-Za-z0-9-]{0,62}"
    default: str = ""


@dataclass(frozen=True)
class Place:
    """The same service in another country, with its own address and its own keys."""

    label: str
    base_url: str
    key_page: str
    models_url: str | None = None


@dataclass(frozen=True)
class Known:
    label: str
    base_url: str  # may hold blanks, such as {account}
    key_page: str | None = None
    format: str = "openai"
    auth: str = "bearer"
    note: str = ""
    models_url: str | None = None  # where it lists its models, if not in the usual place
    key_env: str | None = None
    kind: str = "maker"
    free: bool = False  # has models that cost nothing, within limits
    free_names: str = ""  # how those models' names end, when the others cost money
    blanks: tuple[Blank, ...] = ()
    places: tuple[Place, ...] = ()  # besides the usual one
    names: str = ""  # why its model names must be typed, if its list does not hold them

    def fill(self, values: dict[str, str] | None = None, place: str | None = None) -> str:
        """The full address. Raises ValueError with a message for the person."""
        if place:
            for other in self.places:
                if other.label == place:
                    return other.base_url
            raise ValueError(f"{self.label} has no region called {place}.")
        url = self.base_url
        for blank in self.blanks:
            value = ((values or {}).get(blank.name) or blank.default).strip()
            if not re.fullmatch(blank.pattern, value):
                raise ValueError(f"Check the {blank.label[0].lower() + blank.label[1:]}.")
            url = url.replace(f"{{{blank.name}}}", value)
        return url

    def provider(self, values: dict[str, str] | None = None, place: str | None = None) -> Provider:
        return Provider(
            base_url=self.fill(values, place),
            format=self.format,
            auth=self.auth,
            key_env=self.key_env,
        )

    def list_url(self, base_url: str) -> str | None:
        """Where this service lists its models, for the address a person connected."""
        for place in self.places:
            if place.base_url == base_url:
                return place.models_url
        if not self.models_url:
            return None
        shape = re.escape(self.base_url)
        for blank in self.blanks:
            shape = shape.replace(re.escape(f"{{{blank.name}}}"), f"(?P<{blank.name}>[^/]+)")
        if not (found := re.fullmatch(shape, base_url)):
            return None  # the person changed the address by hand
        return self.models_url.format(**found.groupdict())


def port(number: int) -> tuple[Blank]:
    return (Blank("port", "Port", "Change it only if you did.", r"[1-9]\d{1,4}", str(number)),)


MAKERS = {
    "anthropic": Known(
        "Anthropic",
        "https://api.anthropic.com",
        "https://platform.claude.com/settings/keys",
        format="anthropic",
        auth="x-api-key",
        note="Claude",
        key_env="ANTHROPIC_API_KEY",
    ),
    "openai": Known(
        "OpenAI",
        "https://api.openai.com/v1",
        "https://platform.openai.com/api-keys",
        note="GPT",
        key_env="OPENAI_API_KEY",
    ),
    "gemini": Known(
        "Google Gemini",
        "https://generativelanguage.googleapis.com/v1beta/openai",
        "https://aistudio.google.com/apikey",
        note="Gemini and Gemma",
        key_env="GEMINI_API_KEY",
        free=True,
    ),
    "deepseek": Known(
        "DeepSeek",
        "https://api.deepseek.com/anthropic",
        "https://platform.deepseek.com/api_keys",
        format="anthropic",
        auth="x-api-key",
        note="Low-cost models",
        models_url="https://api.deepseek.com/models",
        key_env="DEEPSEEK_API_KEY",
    ),
    "mistral": Known(
        "Mistral",
        "https://api.mistral.ai/v1",
        "https://console.mistral.ai/api-keys",
        note="Mistral and Codestral",
        key_env="MISTRAL_API_KEY",
    ),
    "xai": Known(
        "xAI",
        "https://api.x.ai/v1",
        "https://console.x.ai",
        note="Grok",
        key_env="XAI_API_KEY",
    ),
    "meta": Known(
        "Meta",
        "https://api.meta.ai/v1",
        "https://dev.meta.ai/",
        note="Meta's own models",
        key_env="META_MODEL_API_KEY",
    ),
    "moonshot": Known(
        "Moonshot AI",
        "https://api.moonshot.ai/anthropic",
        "https://platform.kimi.ai/console/api-keys",
        format="anthropic",
        note="Kimi",
        models_url="https://api.moonshot.ai/v1/models",
        key_env="MOONSHOT_API_KEY",
        places=(
            Place(
                "China",
                "https://api.moonshot.cn/anthropic",
                "https://platform.kimi.com/console/api-keys",
                "https://api.moonshot.cn/v1/models",
            ),
        ),
    ),
    "zai": Known(
        "Z.ai",
        "https://api.z.ai/api/paas/v4",
        "https://z.ai/manage-apikey/apikey-list",
        note="GLM",
        key_env="ZAI_API_KEY",
        free=True,
        free_names="-flash",
        places=(
            Place(
                "China (Zhipu)",
                "https://open.bigmodel.cn/api/paas/v4",
                "https://open.bigmodel.cn/usercenter/apikeys",
            ),
        ),
    ),
    "qwen": Known(
        "Alibaba Qwen",
        "https://dashscope-intl.aliyuncs.com/apps/anthropic",
        "https://modelstudio.console.alibabacloud.com/",
        format="anthropic",
        note="Through Model Studio",
        models_url="https://dashscope-intl.aliyuncs.com/compatible-mode/v1/models",
        key_env="DASHSCOPE_API_KEY",
        places=(
            Place(
                "United States",
                "https://dashscope-us.aliyuncs.com/apps/anthropic",
                "https://modelstudio.console.alibabacloud.com/",
                "https://dashscope-us.aliyuncs.com/compatible-mode/v1/models",
            ),
            Place(
                "China",
                "https://dashscope.aliyuncs.com/apps/anthropic",
                "https://bailian.console.aliyun.com/",
                "https://dashscope.aliyuncs.com/compatible-mode/v1/models",
            ),
        ),
    ),
    "minimax": Known(
        "MiniMax",
        "https://api.minimax.io/anthropic",
        "https://platform.minimax.io/console/keys",
        format="anthropic",
        note="MiniMax-M models",
        models_url="https://api.minimax.io/v1/models",
        key_env="MINIMAX_API_KEY",
        places=(
            Place(
                "China",
                "https://api.minimax.cn/anthropic",
                "https://platform.minimax.cn/console/keys",
                "https://api.minimax.cn/v1/models",
            ),
        ),
    ),
    "xiaomi": Known(
        "Xiaomi",
        "https://api.xiaomimimo.com/v1",
        "https://platform.xiaomimimo.com/",
        note="MiMo",
        key_env="XIAOMI_API_KEY",
    ),
    "stepfun": Known(
        "StepFun",
        "https://api.stepfun.ai/v1",
        "https://platform.stepfun.ai/interface-key",
        note="Step models",
        key_env="STEPFUN_API_KEY",
        places=(
            Place(
                "China",
                "https://api.stepfun.com/v1",
                "https://platform.stepfun.com/interface-key",
            ),
        ),
    ),
    "longcat": Known(
        "LongCat",
        "https://api.longcat.chat/openai/v1",
        "https://longcat.chat/platform/api_keys",
        note="Meituan's models",
        key_env="LONGCAT_API_KEY",
    ),
    "ling": Known(
        "Ant Ling",
        "https://api.ant-ling.com/v1",
        "https://developer.ant-ling.com/",
        note="Ling and Ring",
        key_env="BAILING_API_TOKEN",
    ),
    "cohere": Known(
        "Cohere",
        "https://api.cohere.ai/compatibility/v1",
        "https://dashboard.cohere.com/api-keys",
        note="Command",
        key_env="COHERE_API_KEY",
        free=True,
    ),
    "sarvam": Known(
        "Sarvam AI",
        "https://api.sarvam.ai/v1",
        "https://dashboard.sarvam.ai",
        note="Made for Indian languages",
        key_env="SARVAM_API_KEY",
    ),
    "inception": Known(
        "Inception",
        "https://api.inceptionlabs.ai/v1",
        "https://platform.inceptionlabs.ai/dashboard/api-keys",
        note="Mercury, very fast",
        key_env="INCEPTION_API_KEY",
    ),
    "arcee": Known(
        "Arcee AI",
        "https://api.arcee.ai/api/v1",
        "https://chat.arcee.ai/",
        note="Trinity",
        key_env="ARCEE_API_KEY",
    ),
    "poolside": Known(
        "Poolside",
        "https://inference.poolside.ai/v1",
        "https://platform.poolside.ai/",
        note="Laguna, made for coding",
        key_env="POOLSIDE_API_KEY",
        free=True,
    ),
    "upstage": Known(
        "Upstage",
        "https://api.upstage.ai/v1",
        "https://console.upstage.ai/api-keys",
        note="Solar",
        key_env="UPSTAGE_API_KEY",
    ),
    "reka": Known(
        "Reka",
        "https://api.reka.ai/v1",
        "https://developer.reka.ai/",
        note="Its own models",
        key_env="REKA_API_KEY",
    ),
    "morph": Known(
        "Morph",
        "https://api.morphllm.com/v1",
        "https://morphllm.com/dashboard/api-keys",
        note="Fast code edits",
        key_env="MORPH_API_KEY",
    ),
}

GATEWAYS = {
    "openrouter": Known(
        "OpenRouter",
        "https://openrouter.ai/api",
        "https://openrouter.ai/settings/keys",
        format="anthropic",
        note="Hundreds of models",
        key_env="OPENROUTER_API_KEY",
        free=True,
        free_names=":free",
    ),
    "vercel": Known(
        "Vercel AI Gateway",
        "https://ai-gateway.vercel.sh",
        "https://vercel.com/dashboard/ai-gateway/api-keys",
        format="anthropic",
        note="Hundreds of models",
        key_env="AI_GATEWAY_API_KEY",
    ),
    "huggingface": Known(
        "Hugging Face",
        "https://router.huggingface.co/v1",
        "https://huggingface.co/settings/tokens",
        note="Open models from many hosts",
        key_env="HF_TOKEN",
    ),
    "opencode": Known(
        "OpenCode Zen",
        "https://opencode.ai/zen/v1",
        "https://opencode.ai/auth",
        note="Models picked for coding",
        key_env="OPENCODE_API_KEY",
        free=True,
        free_names="-free",
    ),
    "kilo": Known(
        "Kilo",
        "https://api.kilo.ai/api/gateway",
        "https://app.kilo.ai/",
        note="Hundreds of models",
        key_env="KILO_API_KEY",
        free=True,
        free_names=":free",
    ),
    "poe": Known(
        "Poe",
        "https://api.poe.com/v1",
        "https://poe.com/api/keys",
        note="Uses your Poe points",
        key_env="POE_API_KEY",
    ),
    "requesty": Known(
        "Requesty",
        "https://router.requesty.ai/v1",
        "https://app.requesty.ai/",
        note="Hundreds of models",
        key_env="REQUESTY_API_KEY",
    ),
    "helicone": Known(
        "Helicone",
        "https://ai-gateway.helicone.ai/v1",
        "https://us.helicone.ai/settings/api-keys",
        note="Gateway with logs",
        key_env="HELICONE_API_KEY",
    ),
    "llmgateway": Known(
        "LLM Gateway",
        "https://api.llmgateway.io/v1",
        "https://llmgateway.io/dashboard",
        note="Open source gateway",
        key_env="LLMGATEWAY_API_KEY",
    ),
    "zenmux": Known(
        "ZenMux",
        "https://zenmux.ai/api/v1",
        "https://zenmux.ai/settings/keys",
        note="Many makers' models",
        key_env="ZENMUX_API_KEY",
    ),
    "aihubmix": Known(
        "AIHubMix",
        "https://aihubmix.com/v1",
        "https://aihubmix.com/token",
        note="Many makers' models",
        key_env="AIHUBMIX_API_KEY",
    ),
    "aimlapi": Known(
        "AI/ML API",
        "https://api.aimlapi.com/v1",
        "https://aimlapi.com/app/keys",
        note="Many makers' models",
        key_env="AIMLAPI_API_KEY",
    ),
    "nanogpt": Known(
        "NanoGPT",
        "https://nano-gpt.com/api/v1",
        "https://nano-gpt.com/api",
        note="Pay per message",
        key_env="NANO_GPT_API_KEY",
    ),
    "edenai": Known(
        "Eden AI",
        "https://api.edenai.run/v3",
        "https://app.edenai.run/",
        note="Many makers' models",
        key_env="EDENAI_API_KEY",
    ),
    "cortecs": Known(
        "Cortecs",
        "https://api.cortecs.ai/v1",
        "https://cortecs.ai/",
        note="European hosts",
        key_env="CORTECS_API_KEY",
    ),
}

HOSTS = {
    "groq": Known(
        "Groq",
        "https://api.groq.com/openai/v1",
        "https://console.groq.com/keys",
        note="Very fast",
        key_env="GROQ_API_KEY",
        free=True,
    ),
    "cerebras": Known(
        "Cerebras",
        "https://api.cerebras.ai/v1",
        "https://cloud.cerebras.ai",
        note="Very fast",
        key_env="CEREBRAS_API_KEY",
        free=True,
    ),
    "nvidia": Known(
        "NVIDIA",
        "https://integrate.api.nvidia.com/v1",
        "https://build.nvidia.com/settings/api-keys",
        note="Free to try, with limits",
        key_env="NVIDIA_API_KEY",
        free=True,
    ),
    "sambanova": Known(
        "SambaNova",
        "https://api.sambanova.ai/v1",
        "https://cloud.sambanova.ai/apis",
        note="Very fast",
        key_env="SAMBANOVA_API_KEY",
    ),
    "together": Known(
        "Together AI",
        "https://api.together.xyz/v1",
        "https://api.together.ai/settings/api-keys",
        note="Many open models",
        key_env="TOGETHER_API_KEY",
    ),
    "fireworks": Known(
        "Fireworks",
        "https://api.fireworks.ai/inference/v1",
        "https://app.fireworks.ai/settings/users/api-keys",
        note="Many open models",
        key_env="FIREWORKS_API_KEY",
    ),
    "deepinfra": Known(
        "DeepInfra",
        "https://api.deepinfra.com/v1/openai",
        "https://deepinfra.com/dash/keys",
        note="Many open models",
        key_env="DEEPINFRA_API_KEY",
    ),
    "nebius": Known(
        "Nebius",
        "https://api.tokenfactory.nebius.com/v1",
        "https://tokenfactory.nebius.com/",
        note="Token Factory",
        key_env="NEBIUS_API_KEY",
    ),
    "novita": Known(
        "Novita AI",
        "https://api.novita.ai/openai/v1",
        "https://novita.ai/settings/key-management",
        note="Many open models",
        key_env="NOVITA_API_KEY",
    ),
    "siliconflow": Known(
        "SiliconFlow",
        "https://api.siliconflow.com/v1",
        "https://cloud.siliconflow.com/account/ak",
        note="Many open models",
        key_env="SILICONFLOW_API_KEY",
        places=(
            Place(
                "China",
                "https://api.siliconflow.cn/v1",
                "https://cloud.siliconflow.cn/account/ak",
            ),
        ),
    ),
    "baseten": Known(
        "Baseten",
        "https://inference.baseten.co/v1",
        "https://app.baseten.co/settings/api_keys",
        note="Open models",
        key_env="BASETEN_API_KEY",
    ),
    "friendli": Known(
        "Friendli",
        "https://api.friendli.ai/serverless/v1",
        "https://friendli.ai/suite",
        note="Open models",
        key_env="FRIENDLI_TOKEN",
    ),
    "featherless": Known(
        "Featherless",
        "https://api.featherless.ai/v1",
        "https://featherless.ai/account/api-keys",
        note="Thousands of open models",
        key_env="FEATHERLESS_API_KEY",
    ),
    "parasail": Known(
        "Parasail",
        "https://api.parasail.io/v1",
        "https://platform.parasail.io/keys",
        note="Open models",
        key_env="PARASAIL_API_KEY",
    ),
    "chutes": Known(
        "Chutes",
        "https://llm.chutes.ai/v1",
        "https://chutes.ai/account/access/",
        note="Open models",
        key_env="CHUTES_API_KEY",
    ),
    "inference-net": Known(
        "Inference.net",
        "https://api.inference.net/v1",
        "https://inference.net/dashboard/api-keys",
        note="Open models",
        key_env="INFERENCE_API_KEY",
    ),
    "gmicloud": Known(
        "GMI Cloud",
        "https://api.gmi-serving.com/v1",
        "https://console.gmicloud.ai/",
        note="Open models",
        key_env="GMICLOUD_API_KEY",
    ),
    "io-net": Known(
        "io.net",
        "https://api.intelligence.io.solutions/api/v1",
        "https://ai.io.net/ai/api-keys",
        note="Open models",
        key_env="IOINTELLIGENCE_API_KEY",
    ),
    "wandb": Known(
        "Weights & Biases",
        "https://api.inference.wandb.ai/v1",
        "https://wandb.ai/authorize",
        note="W&B Inference",
        key_env="WANDB_API_KEY",
    ),
    "modelscope": Known(
        "ModelScope",
        "https://api-inference.modelscope.cn/v1",
        "https://modelscope.cn/my/myaccesstoken",
        note="Alibaba's open model hub",
        key_env="MODELSCOPE_API_KEY",
        free=True,
    ),
    "ollama-cloud": Known(
        "Ollama Cloud",
        "https://ollama.com/v1",
        "https://ollama.com/settings/keys",
        note="Large open models",
        key_env="OLLAMA_API_KEY",
    ),
    "venice": Known(
        "Venice",
        "https://api.venice.ai/api/v1",
        "https://venice.ai/settings/api",
        note="Focused on privacy",
        key_env="VENICE_API_KEY",
    ),
    "tinfoil": Known(
        "Tinfoil",
        "https://inference.tinfoil.sh/v1",
        "https://tinfoil.sh/",
        note="Focused on privacy",
        key_env="TINFOIL_API_KEY",
    ),
}

CLOUDS = {
    "bedrock": Known(
        "Amazon Bedrock",
        "https://bedrock-mantle.{region}.api.aws/v1",
        "https://console.aws.amazon.com/bedrock/home#/api-keys",
        note="Uses a Bedrock API key",
        key_env="AWS_BEARER_TOKEN_BEDROCK",
        blanks=(
            Blank(
                "region",
                "AWS region",
                "Such as us-east-1 or ap-south-1.",
                r"[a-z]{2}(-[a-z]+)+-\d",
                "us-east-1",
            ),
        ),
    ),
    "azure": Known(
        "Microsoft Azure",
        "https://{resource}.openai.azure.com/openai/v1",
        "https://ai.azure.com/",
        auth="api-key",
        note="Models you deployed",
        key_env="AZURE_OPENAI_API_KEY",
        blanks=(
            Blank(
                "resource",
                "Resource name",
                "The first part of your address, before .openai.azure.com.",
            ),
        ),
        names="Azure uses the name you gave the deployment. Type it in the search box.",
    ),
    "cloudflare": Known(
        "Cloudflare",
        "https://api.cloudflare.com/client/v4/accounts/{account}/ai/v1",
        "https://dash.cloudflare.com/profile/api-tokens",
        note="Workers AI",
        models_url="https://api.cloudflare.com/client/v4/accounts/{account}/ai/models/search"
        "?per_page=100",
        key_env="CLOUDFLARE_API_TOKEN",
        blanks=(
            Blank("account", "Account ID", "On your Cloudflare dashboard.", r"[0-9a-fA-F]{32}"),
        ),
    ),
    "snowflake": Known(
        "Snowflake Cortex",
        "https://{account}.snowflakecomputing.com/api/v2/cortex/v1",
        "https://app.snowflake.com/",
        note="Uses an access token",
        key_env="SNOWFLAKE_CORTEX_PAT",
        blanks=(Blank("account", "Account identifier", "Such as myorg-account1."),),
        names="Snowflake does not list its models here. Type a name from its documentation.",
    ),
    "digitalocean": Known(
        "DigitalOcean",
        "https://inference.do-ai.run/v1",
        "https://cloud.digitalocean.com/gen-ai",
        note="Many makers' models",
        key_env="DIGITALOCEAN_ACCESS_TOKEN",
    ),
    "byteplus": Known(
        "BytePlus ModelArk",
        "https://ark.ap-southeast.bytepluses.com/api/v3",
        "https://console.byteplus.com/ark",
        note="Seed, from ByteDance",
        key_env="BYTEPLUS_API_KEY",
        places=(
            Place(
                "China (Volcengine)",
                "https://ark.cn-beijing.volces.com/api/v3",
                "https://console.volcengine.com/ark",
            ),
        ),
    ),
    "tencent": Known(
        "Tencent Cloud",
        "https://tokenhub-intl.tencentcloudmaas.com/v1",
        "https://console.tencentcloud.com/",
        note="Hunyuan and others",
        key_env="TENCENT_TOKENHUB_API_KEY",
    ),
    "scaleway": Known(
        "Scaleway",
        "https://api.scaleway.ai/v1",
        "https://console.scaleway.com/iam/api-keys",
        note="Hosted in Europe",
        key_env="SCALEWAY_API_KEY",
    ),
    "ovhcloud": Known(
        "OVHcloud",
        "https://oai.endpoints.kepler.ai.cloud.ovh.net/v1",
        "https://endpoints.ai.cloud.ovh.net/",
        note="Hosted in Europe",
        key_env="OVHCLOUD_API_KEY",
    ),
    "ionos": Known(
        "IONOS",
        "https://openai.inference.de-txl.ionos.com/v1",
        "https://dcd.ionos.com/",
        note="Hosted in Germany",
        key_env="IONOS_API_KEY",
    ),
    "hetzner": Known(
        "Hetzner",
        "https://inference.hetzner.com/v1",
        "https://docs.hetzner.com/ai/inference-api/overview",
        note="Hosted in Europe",
        key_env="HETZNER_API_KEY",
    ),
    "infomaniak": Known(
        "Infomaniak",
        "https://api.infomaniak.com/2/ai/{product}/openai/v1",
        "https://manager.infomaniak.com/",
        note="Hosted in Switzerland",
        key_env="INFOMANIAK_API_KEY",
        blanks=(Blank("product", "Product ID", "The number of your AI product.", r"\d{1,12}"),),
    ),
    "nscale": Known(
        "Nscale",
        "https://inference.api.nscale.com/v1",
        "https://console.nscale.com/",
        note="Hosted in Europe",
        key_env="NSCALE_SERVICE_TOKEN",
    ),
    "vultr": Known(
        "Vultr",
        "https://api.vultrinference.com/v1",
        "https://my.vultr.com/",
        note="Open models",
        key_env="VULTR_API_KEY",
    ),
    "crusoe": Known(
        "Crusoe",
        "https://api.inference.crusoecloud.com/v1",
        "https://console.crusoecloud.com/",
        note="Open models",
        key_env="CRUSOE_API_KEY",
    ),
}

LOCAL = {
    "ollama": Known("Ollama", "http://localhost:11434/v1", note="Port 11434"),
    "lmstudio": Known("LM Studio", "http://localhost:1234/v1", note="Port 1234"),
    "llamacpp": Known(
        "llama.cpp", "http://localhost:{port}/v1", note="llama-server", blanks=port(8080)
    ),
    "vllm": Known("vLLM", "http://localhost:{port}/v1", note="vllm serve", blanks=port(8000)),
    "jan": Known("Jan", "http://localhost:{port}/v1", note="Its local server", blanks=port(1337)),
    "docker": Known(
        "Docker Model Runner",
        "http://localhost:{port}/engines/v1",
        note="In Docker Desktop",
        blanks=port(12434),
    ),
    "localai": Known(
        "LocalAI", "http://localhost:{port}/v1", note="Self-hosted", blanks=port(8080)
    ),
    "koboldcpp": Known(
        "KoboldCpp", "http://localhost:{port}/v1", note="GGUF models", blanks=port(5001)
    ),
}


def _of(kind: str, items: dict[str, Known], **more) -> dict[str, Known]:
    return {name: replace(item, kind=kind, **more) for name, item in items.items()}


CATALOG = {
    **_of("maker", MAKERS),
    **_of("gateway", GATEWAYS),
    **_of("host", HOSTS),
    **_of("cloud", CLOUDS),
    **_of("local", LOCAL, auth="none"),
}


def models_url(name: str, provider: Provider) -> str:
    if (known := CATALOG.get(name)) and (listed := known.list_url(provider.base_url)):
        return listed
    return provider.base_url + ("/v1/models" if provider.format == "anthropic" else "/models")
