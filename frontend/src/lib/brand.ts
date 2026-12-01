/**
 * White-label branding, resolved at build time from NEXT_PUBLIC_BRAND_* variables.
 *
 * Defaults are generic ("FinWise"). To brand a deployment for a client, put the
 * values in a git-ignored `frontend/.env.production.local` (used by
 * deploy-frontend.sh) and `frontend/.env.development.local` (local dev).
 * Each variable must be referenced literally so Next.js can inline it.
 */
const productName = process.env.NEXT_PUBLIC_BRAND_PRODUCT_NAME || "FinWise";
const clientName = process.env.NEXT_PUBLIC_BRAND_CLIENT_NAME || "";

export const BRAND = {
  productName,
  clientName,
  logoText: process.env.NEXT_PUBLIC_BRAND_LOGO_TEXT || "FW",
  tagline: process.env.NEXT_PUBLIC_BRAND_TAGLINE || "AI Financial Advisor",
  regionLabel: process.env.NEXT_PUBLIC_BRAND_REGION_LABEL || "US East (N. Virginia)",
  /** Page title, e.g. "FinWise" or "FinWise · Client Name". */
  title: clientName ? `${productName} · ${clientName}` : productName,
};
