import { describe, it, expect } from "vitest";
import en from "../../locales/en.json";
import he from "../../locales/he.json";

type Tree = { [key: string]: string | Tree };

/** Plural forms differ by language (Hebrew has "two"), so compare base keys. */
const PLURAL_SUFFIX = /_(zero|one|two|few|many|other|plural)$/;

function flattenKeys(tree: Tree, prefix = ""): string[] {
  return Object.entries(tree).flatMap(([key, value]) => {
    const path = prefix ? `${prefix}.${key}` : key;
    return typeof value === "string" ? [path] : flattenKeys(value, path);
  });
}

const baseKeys = (tree: Tree) =>
  new Set(flattenKeys(tree).map((k) => k.replace(PLURAL_SUFFIX, "")));

describe("locale files", () => {
  it("en.json and he.json have identical key sets", () => {
    const enKeys = baseKeys(en as Tree);
    const heKeys = baseKeys(he as Tree);
    const missingInHe = [...enKeys].filter((k) => !heKeys.has(k)).sort();
    const missingInEn = [...heKeys].filter((k) => !enKeys.has(k)).sort();
    expect({ missingInHe, missingInEn }).toEqual({ missingInHe: [], missingInEn: [] });
  });

  it("every plural key has an _other form in both languages", () => {
    for (const [name, tree] of [["en", en], ["he", he]] as const) {
      const keys = new Set(flattenKeys(tree as Tree));
      const pluralBases = [...keys].filter((k) => PLURAL_SUFFIX.test(k)).map((k) => k.replace(PLURAL_SUFFIX, ""));
      const missingOther = [...new Set(pluralBases)].filter((b) => !keys.has(`${b}_other`));
      expect({ name, missingOther }).toEqual({ name, missingOther: [] });
    }
  });

  it("has no empty translations", () => {
    for (const [name, tree] of [["en", en], ["he", he]] as const) {
      const empty: string[] = [];
      const walk = (node: Tree, prefix = "") => {
        for (const [k, v] of Object.entries(node)) {
          const path = prefix ? `${prefix}.${k}` : k;
          if (typeof v === "string") {
            if (!v.trim()) empty.push(path);
          } else walk(v, path);
        }
      };
      walk(tree as Tree);
      expect({ name, empty }).toEqual({ name, empty: [] });
    }
  });
});
