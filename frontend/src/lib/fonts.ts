/**
 * Self-hosted web fonts (no Google Fonts requests; bundled by Vite and
 * served from 'self', so the CSP needs no third-party font hosts).
 *
 * Only the subsets/weights the UI uses are imported:
 *  - Noto Sans Hebrew (Hebrew UI, incl. its Latin glyphs) 400–700
 *  - Inter (English UI) 400–700
 *  - Merriweather (brand/serif headings) 400, 700
 *  - Frank Ruhl Libre (Hebrew serif headings — the classic Hebrew book and court face) 500, 700
 */
import "@fontsource/noto-sans-hebrew/hebrew-400.css";
import "@fontsource/noto-sans-hebrew/hebrew-500.css";
import "@fontsource/noto-sans-hebrew/hebrew-600.css";
import "@fontsource/noto-sans-hebrew/hebrew-700.css";
import "@fontsource/noto-sans-hebrew/latin-400.css";
import "@fontsource/noto-sans-hebrew/latin-500.css";
import "@fontsource/noto-sans-hebrew/latin-600.css";
import "@fontsource/noto-sans-hebrew/latin-700.css";
import "@fontsource/inter/latin-400.css";
import "@fontsource/inter/latin-500.css";
import "@fontsource/inter/latin-600.css";
import "@fontsource/inter/latin-700.css";
import "@fontsource/merriweather/latin-400.css";
import "@fontsource/merriweather/latin-700.css";
import "@fontsource/frank-ruhl-libre/hebrew-500.css";
import "@fontsource/frank-ruhl-libre/hebrew-700.css";
