import type { Zone } from "../types/index.js";
import { copy, type TranslationKey } from "./index.js";

const zoneKeys: Record<string, { name: TranslationKey; description: TranslationKey }> = {
  game: { name: "catalog:taxonomy.zones.game.name", description: "catalog:taxonomy.zones.game.description" },
  companion: { name: "catalog:taxonomy.zones.companion.name", description: "catalog:taxonomy.zones.companion.description" },
  function: { name: "catalog:taxonomy.zones.function.name", description: "catalog:taxonomy.zones.function.description" },
  entertainment: { name: "catalog:taxonomy.zones.entertainment.name", description: "catalog:taxonomy.zones.entertainment.description" },
  tool: { name: "catalog:taxonomy.zones.tool.name", description: "catalog:taxonomy.zones.tool.description" },
};

const standardTagTranslationKeys = [
  "submission:auto.upload.game", "submission:auto.upload.query", "submission:auto.upload.strategy", "submission:auto.upload.auxiliary", "submission:auto.upload.playWith", "submission:auto.upload.interactive", "submission:auto.upload.emotion", "submission:auto.upload.enhance",
  "submission:auto.upload.function", "submission:auto.upload.tool", "submission:auto.upload.system", "submission:auto.upload.monitor", "submission:auto.upload.entertainment", "submission:auto.upload.music", "submission:auto.upload.video", "submission:auto.upload.joke",
  "submission:auto.upload.develop", "submission:auto.submissionDetailWorkspace.code", "submission:auto.upload.api", "submission:auto.upload.ai", "submission:auto.upload.image", "submission:auto.upload.generate", "submission:auto.upload.translate", "submission:auto.upload.language",
  "submission:auto.upload.study", "submission:auto.upload.schedule", "submission:auto.upload.task", "submission:auto.upload.manage", "submission:auto.upload.remind", "submission:auto.upload.weather", "submission:auto.upload.statistics", "submission:auto.upload.data",
] satisfies TranslationKey[];

const standardTagKeys = new Map(
  standardTagTranslationKeys.map((key) => [copy(key, { lng: "zh-CN" }), key]),
);

export function localizedZone(zone: Zone): Zone {
  const keys = zoneKeys[zone.id];
  return keys
    ? { ...zone, name: copy(keys.name), description: copy(keys.description) }
    : zone;
}

export function localizedTag(tag: string): string {
  const key = standardTagKeys.get(tag);
  return key ? copy(key) : tag;
}
