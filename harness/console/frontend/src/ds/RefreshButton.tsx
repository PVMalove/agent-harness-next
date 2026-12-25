/* A button whose refresh icon spins while loading or for a short pulse right after a click. */
import { useEffect, useRef, useState } from "react";
import type { ButtonHTMLAttributes, ReactNode } from "react";
import { Icon } from "../icons";

const MIN_SPIN_MS = 650;

export interface RefreshButtonProps extends Omit<ButtonHTMLAttributes<HTMLButtonElement>, "type"> {
  iconClassName?: string;
  loading?: boolean;
  children?: ReactNode;
}

export function RefreshButton({
  iconClassName = "ds-ic-sm",
  loading = false,
  onClick,
  children,
  ...rest
}: RefreshButtonProps) {
  const [pulsing, setPulsing] = useState(false);
  const timer = useRef<number | null>(null);

  useEffect(() => {
    return () => {
      if (timer.current !== null) window.clearTimeout(timer.current);
    };
  }, []);

  const spinning = loading || pulsing;
  const iconCls = spinning ? `${iconClassName} ds-spinner-icon` : iconClassName;

  return (
    <button
      {...rest}
      type="button"
      data-spinning={spinning ? "true" : undefined}
      onClick={(event) => {
        if (timer.current !== null) window.clearTimeout(timer.current);
        setPulsing(true);
        timer.current = window.setTimeout(() => {
          timer.current = null;
          setPulsing(false);
        }, MIN_SPIN_MS);
        onClick?.(event);
      }}
    >
      <Icon name="refresh" className={iconCls} />
      {children}
    </button>
  );
}
