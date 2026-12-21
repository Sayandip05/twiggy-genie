interface GenieMarkProps {
  className?: string;
}

/** Crisp minimalist food-cloche & sparkle mark matching the reference badge style. */
export function GenieMark({ className = "h-8 w-8" }: GenieMarkProps) {
  return (
    <svg
      viewBox="0 0 32 32"
      fill="none"
      xmlns="http://www.w3.org/2000/svg"
      className={className}
      aria-hidden="true"
    >
      {/* Cloche handle */}
      <circle cx="16" cy="9.2" r="2" fill="currentColor" />
      {/* Cloche dome */}
      <path
        d="M6.5 21.5C6.5 16.05 10.75 11.7 16 11.7C21.25 11.7 25.5 16.05 25.5 21.5H6.5Z"
        fill="currentColor"
      />
      {/* Serving tray */}
      <rect x="4.5" y="23" width="23" height="2.6" rx="1.3" fill="currentColor" />
      {/* Small genie sparkle */}
      <path
        d="M24.8 6.4L25.4 8.2L27.2 8.8L25.4 9.4L24.8 11.2L24.2 9.4L22.4 8.8L24.2 8.2L24.8 6.4Z"
        fill="currentColor"
        opacity="0.9"
      />
    </svg>
  );
}
