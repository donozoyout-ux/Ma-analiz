import { useEffect, useState, useRef } from "react";

export function useReducedMotion(): { reduced: boolean; setReduced: (value: boolean) => void } {
  const [reduced, setReduced] = useState(false);
  const mounted = useRef(false);

  useEffect(() => {
    mounted.current = true;
    const prefersReduced = window.matchMedia("(prefers-reduced-motion: reduce)");
    
    const listener = () => {
      if (mounted.current) {
        setReduced(prefersReduced.matches);
      }
    };
    
    prefersReduced.addEventListener("change", listener);
    
    if (prefersReduced.matches) {
      setReduced(true);
    }
    
    return () => {
      prefersReduced.removeEventListener("change", listener);
    };
  }, []);

  return { reduced, setReduced };
}