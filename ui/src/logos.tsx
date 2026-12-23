import { cn } from "@/lib/utils";

/** Company marks from Lobe Icons (MIT), drawn inline so the plain ones follow the text colour.
 *  Marks whose colours are too dark to see on the dark theme use the plain version. */
const FILES = import.meta.glob<string>(
  "../node_modules/@lobehub/icons-static-svg/icons/{anthropic,openai,gemini-color,deepseek,mistral-color,xai,meta-color,moonshot,zai,qwen,minimax-color,xiaomimimo,stepfun-color,longcat-color,ling,cohere-color,inception,arcee,poolside,upstage-color,reka,morph-color,openrouter,vercel,huggingface-color,opencode,kilocode,poe-color,llmgateway,zenmux,aihubmix-color,aimlapi,groq,cerebras-color,nvidia-color,sambanova-color,together-color,fireworks,deepinfra,nebius,novita-color,siliconcloud,baseten,friendli,featherless-color,parasail,chutes,inference,gmicloud,ionet,wandb-color,modelscope-color,ollama,venice-color,bedrock,azure-color,cloudflare-color,snowflake-color,digitalocean,volcengine-color,crusoe-color,lmstudio,vllm-color,antigravity-color,codex-color,githubcopilot}.svg",
  { eager: true, import: "default", query: "?raw" },
);

const MARKS = Object.fromEntries(
  Object.entries(FILES).map(([path, svg]) => [
    (path.split("/").pop() as string).replace(/(-color)?\.svg$/, ""),
    svg,
  ]),
);

/** Where the mark's name is not the provider's. */
const OTHER: Record<string, string> = {
  xiaomi: "xiaomimimo",
  kilo: "kilocode",
  siliconflow: "siliconcloud",
  "inference-net": "inference",
  "io-net": "ionet",
  "ollama-cloud": "ollama",
  byteplus: "volcengine",
  copilot: "githubcopilot",
};

/** The company's mark, or its first letter. The name always stands beside it. */
export function Logo({
  name,
  label,
  className,
}: {
  name: string;
  label: string;
  className?: string;
}) {
  const mark = MARKS[OTHER[name] ?? name];
  const box = cn(
    "grid size-9 shrink-0 place-items-center rounded-lg bg-muted [&_svg]:size-5",
    className,
  );
  return mark ? (
    // biome-ignore lint/security/noDangerouslySetInnerHtml: files from this build, never input
    <span aria-hidden="true" className={box} dangerouslySetInnerHTML={{ __html: mark }} />
  ) : (
    <span aria-hidden="true" className={cn(box, "font-semibold text-muted-foreground")}>
      {label.charAt(0).toUpperCase()}
    </span>
  );
}
