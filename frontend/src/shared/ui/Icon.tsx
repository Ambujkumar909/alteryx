import { memo } from 'react';
import * as Lucide from 'lucide-react';
import type { LucideProps } from 'lucide-react';

type IconName = keyof typeof Lucide;

interface Props extends Omit<LucideProps, 'ref'> {
  name: string;
}

/** Resolve a lucide icon by name; falls back to a neutral square. */
export const Icon = memo(function Icon({ name, size = 16, strokeWidth = 2, ...rest }: Props) {
  const Cmp = (Lucide as Record<string, unknown>)[name as IconName] as
    | React.ComponentType<LucideProps>
    | undefined;
  const Fallback = Lucide.Square;
  const C = Cmp ?? Fallback;
  return <C size={size} strokeWidth={strokeWidth} {...rest} />;
});
