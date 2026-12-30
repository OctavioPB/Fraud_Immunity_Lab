/**
 * Describes the background workflows. It shows no run status, because the API cannot
 * read Airflow yet. Do not add status, times or counts here unless they are live.
 */
interface Workflow {
  id: string;
  label: string;
  description: string;
  schedule: string;
}

const WORKFLOWS: Workflow[] = [
  {
    id: "attack_orchestrator",
    label: "Attack Orchestrator",
    description:
      "Generates a synthetic attack, injects it, runs a detection check and updates the score. Dry runs do not count.",
    schedule: "Every 6 hours by default",
  },
  {
    id: "scenario_coverage_dag",
    label: "Scenario Coverage",
    description: "Reads the recall of each attack type and reports the ones below target.",
    schedule: "Daily 00:30 UTC",
  },
  {
    id: "community_detection_dag",
    label: "Fraud Ring Detection",
    description:
      "Louvain community detection on the SENT_TO graph. High-risk rings published to Kafka.",
    schedule: "Daily 02:00 UTC",
  },
  {
    id: "profile_refresh_dag",
    label: "Profile Refresh",
    description: "Rebuilds stale Pinecone behavioral profiles and injects new synthetic scenarios.",
    schedule: "Daily 01:00 UTC",
  },
];

export default function RedTeamStatus() {
  return (
    <section
      id="redteam"
      style={{
        padding: "56px 0 0",
      }}
    >
      {/* Eyebrow */}
      <div
        style={{
          display: "inline-flex",
          alignItems: "center",
          gap: 8,
          fontSize: 9,
          fontFamily: "var(--fb)",
          fontWeight: 500,
          letterSpacing: "4px",
          textTransform: "uppercase",
          color: "var(--gold)",
          marginBottom: 10,
        }}
      >
        <div
          style={{
            width: 24,
            height: 1,
            flexShrink: 0,
            backgroundColor: "var(--gold)",
          }}
        />
        Red-Team Workflows
      </div>

      <div
        style={{
          display: "flex",
          justifyContent: "space-between",
          alignItems: "flex-end",
          marginBottom: 28,
          flexWrap: "wrap",
          gap: 12,
        }}
      >
        <div>
          <h2
            style={{
              fontFamily: "'Fraunces', Georgia, serif",
              fontSize: 22,
              fontWeight: 300,
              color: "var(--dark)",
              margin: "0 0 4px",
              lineHeight: 1.25,
            }}
          >
            Background <em style={{ fontStyle: "italic" }}>Workflows</em>
          </h2>
          <p
            style={{
              fontFamily: "var(--fb)",
              fontSize: 13,
              color: "var(--mid)",
              margin: 0,
            }}
          >
            What runs in Airflow, and when · All times UTC
          </p>
        </div>
      </div>

      <div
        style={{
          display: "grid",
          gridTemplateColumns: "repeat(2, 1fr)",
          gap: 16,
        }}
      >
        {WORKFLOWS.map((dag) => {
          return (
            <div
              key={dag.id}
              style={{
                backgroundColor: "var(--white)",
                borderRadius: 12,
                overflow: "hidden",
                boxShadow: "0 1px 4px rgba(0,51,102,0.08)",
              }}
            >
              {/* Accent bar — always gold per structural border rule */}
              <div style={{ height: 3, backgroundColor: "var(--gold)" }} />

              <div style={{ padding: "20px 24px 24px" }}>
                {/* Header row */}
                <div
                  style={{
                    display: "flex",
                    justifyContent: "space-between",
                    alignItems: "flex-start",
                    marginBottom: 10,
                  }}
                >
                  <div>
                    <div
                      style={{
                        fontFamily: "var(--fb)",
                        fontSize: 14,
                        fontWeight: 600,
                        color: "var(--dark)",
                        marginBottom: 2,
                      }}
                    >
                      {dag.label}
                    </div>
                    <div
                      style={{
                        fontFamily: "var(--fb)",
                        fontSize: 9,
                        letterSpacing: "2px",
                        textTransform: "uppercase",
                        color: "var(--mid)",
                      }}
                    >
                      {dag.schedule}
                    </div>
                  </div>
                </div>

                <p
                  style={{
                    fontFamily: "var(--fb)",
                    fontSize: 12,
                    color: "#475569",
                    lineHeight: 1.65,
                    margin: 0,
                  }}
                >
                  {dag.description}
                </p>
              </div>
            </div>
          );
        })}
      </div>

      {/* Callout note — live status is not available */}
      <div
        style={{
          marginTop: 20,
          backgroundColor: "var(--white)",
          borderRadius: 10,
          padding: "14px 20px",
          boxShadow: "0 1px 3px rgba(0,51,102,0.07)",
          borderLeft: "3px solid var(--gold)",
          display: "flex",
          alignItems: "center",
          gap: 16,
        }}
      >
        <div>
          <div
            style={{
              fontFamily: "var(--fb)",
              fontSize: 9,
              fontWeight: 700,
              letterSpacing: "1.5px",
              textTransform: "uppercase",
              color: "var(--gold)",
              marginBottom: 4,
            }}
          >
            Live status not connected
          </div>
          <div
            style={{
              fontFamily: "var(--fb)",
              fontSize: 12,
              color: "#475569",
              lineHeight: 1.6,
            }}
          >
            This page cannot show whether these workflows are running or whether the kill switch is
            on. Check Airflow for both. Setting the Airflow Variable{" "}
            <code
              style={{
                fontFamily: "Courier New, monospace",
                backgroundColor: "var(--primary-10)",
                padding: "1px 5px",
                borderRadius: 3,
                fontSize: 11,
              }}
            >
              RED_TEAM_ENABLED
            </code>{" "}
            to false stops new synthetic fraud runs.
          </div>
        </div>
      </div>
    </section>
  );
}
