/** Marks values that come from the admin seeder. Same look as demo alerts. */
export default function DemoTag() {
  return (
    <span
      style={{
        display: "inline-block",
        fontFamily: "var(--fb)",
        fontSize: 10,
        fontWeight: 600,
        letterSpacing: "1px",
        textTransform: "uppercase",
        color: "#7A3800",
        backgroundColor: "#FEF0E6",
        borderRadius: 4,
        padding: "3px 8px",
        whiteSpace: "nowrap",
      }}
    >
      Demo data
    </span>
  );
}
