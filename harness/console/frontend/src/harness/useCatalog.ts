/* The catalog of a job section for a page's own command list. It only listens: the page's
   CommandPanel of the same section asks for the catalog on mount and after every reconnect, and
   the client hands its reply to every job listener. A second request would take one more of the
   connection's few request slots. Running the commands stays with that CommandPanel. */
import { useEffect, useState } from "react";
import type { Section } from "../commands/useJobs";
import { useConsole } from "../useConsole";
import type { CommandDescriptor } from "../ws/jobs";

/** The section's commands; null until the catalog reply arrives. The page must mount a
    CommandPanel of `section` in the same render, so its request follows this subscription. */
export function useCatalog(section: Section): CommandDescriptor[] | null {
  const { client } = useConsole();
  const [commands, setCommands] = useState<CommandDescriptor[] | null>(null);
  useEffect(
    () =>
      client.subscribeJobs((event) => {
        if (event.type === "commands" && event.section === section) setCommands(event.commands);
      }),
    [client, section],
  );
  return commands;
}
