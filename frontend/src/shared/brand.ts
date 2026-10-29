/* Deployment branding. VITE_BRAND=neutral strips the company identity (logo,
   company name, e-mail domain) for demos and screenshots; the default keeps the
   D'Decor deployment exactly as it is. */
const neutral = (import.meta.env.VITE_BRAND ?? '') === 'neutral';

export const BRAND = {
  neutral,
  showLogo: !neutral,
  eyebrow: neutral ? 'Velocity · Data Platform' : "Velocity · D'Decor Data Platform",
  signinHint: neutral ? 'Use your workspace account' : "Use your D'Decor workspace account",
  legal: neutral ? 'Velocity' : "D'Decor Home Fabrics · Velocity",
  emailPlaceholder: neutral ? 'you@company.com' : 'you@ddecor.com',
  newUserPlaceholder: neutral ? 'name@company.com' : 'name@ddecor.com',
};
