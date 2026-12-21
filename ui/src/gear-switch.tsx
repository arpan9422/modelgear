import { motion } from "motion/react";
import { RadioGroup } from "radix-ui";
import { cn } from "@/lib/utils";
import type { Mode } from "./api";

const GEARS: { mode: Mode; label: string; hint: string; on: string; text: string }[] = [
  {
    mode: "light",
    label: "Light",
    hint: "Always use the light model",
    on: "bg-light-wash",
    text: "text-foreground",
  },
  {
    mode: "auto",
    label: "Auto",
    hint: "Let the router choose",
    on: "bg-primary",
    text: "text-primary-foreground",
  },
  {
    mode: "heavy",
    label: "Heavy",
    hint: "Always use the heavy model",
    on: "bg-heavy-wash",
    text: "text-foreground",
  },
];

/** The sliding highlight follows the pattern of Motion Primitives' animated background. */
export function GearSwitch({ mode, onChange }: { mode: Mode; onChange: (mode: Mode) => void }) {
  return (
    <RadioGroup.Root
      aria-label="Which model to use"
      className="flex rounded-lg bg-muted p-0.5"
      // The prompt box moves focus to its first input on any click it hears about.
      onClick={(event) => event.stopPropagation()}
      onValueChange={(next) => onChange(next as Mode)}
      orientation="horizontal"
      value={mode}
    >
      {GEARS.map((gear) => (
        <RadioGroup.Item
          className={cn(
            "relative rounded-md px-3 py-1.5 text-sm",
            mode === gear.mode
              ? `font-medium ${gear.text}`
              : "text-muted-foreground hover:text-foreground",
          )}
          key={gear.mode}
          // Radix picks the focused gear only while the arrow key is still down. Quick taps miss.
          onFocus={() => mode !== gear.mode && onChange(gear.mode)}
          title={gear.hint}
          value={gear.mode}
        >
          {mode === gear.mode && (
            <motion.span
              className={cn("absolute inset-0 rounded-md", gear.on)}
              layoutDependency={mode}
              layoutId="gear"
              transition={{ type: "spring", bounce: 0.15, duration: 0.35 }}
            />
          )}
          <span className="relative">{gear.label}</span>
        </RadioGroup.Item>
      ))}
    </RadioGroup.Root>
  );
}
