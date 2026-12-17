# Azure Connector Namespace and RSS

A successful read can still lose an article. This lab calls a real Azure RSS connection, then restarts a local consumer after saving only one of two posts published in the same second. The feed and both article identifiers are public. No email, queue or webhook is involved.

[Read the Nextrazen guide](https://www.nextrazen.com/blog/azure-connector-namespace-rss)

![Azure returns two articles at 14:10:36 UTC. After storing one, retrying at the exact timestamp loses the second. Moving back one second and storing unique IDs recovers both.](rss-flow.png)

## Offline checks

Run with Python 3.10+ and its standard library, including SQLite.

```bash
python3 -B -m unittest -v
```

Six checks exercise the partial batch, source preflight, connector errors and cleanup guards without calling Azure.

## Run on a real subscription

Use Bash, Python 3 and the Azure CLI. Tested with Azure CLI 2.94.1, North Europe and the 2026-05-01-preview ARM API on 18 December 2026 in Brussels. The service is generally available. This example uses a preview management API.

Use a dedicated sandbox. You need permissions to create and delete resource groups, create and delete a Microsoft.Web connector gateway and connection, and invoke the connection. Ask the administrator to confirm Microsoft.Web is registered. The script never changes subscription registrations. The RSS connector takes no login for this public feed.

Three standard connector operations and any additional metered calls or retention may be billed. At the observed North Europe rate of USD 0.000179 per standard call, three single-call reads would cost USD 0.000537 before tax and any other charges. Check [Azure pricing](https://azure.microsoft.com/en-us/pricing/details/logic-apps/) first.

```bash
az login
az account show --query '{name:name,state:state}' -o table
# Confirm the displayed name is your disposable sandbox before continuing.
SUB=$(az account show --query id -o tsv)
az provider show -n Microsoft.Web --subscription "$SUB" --query registrationState -o tsv
python3 -Bu lab.py --subscription "$SUB" --run
```

If North Europe is unavailable, supply an eligible region using `--region`. A supported location in provider metadata does not guarantee capacity. Our first West Europe request was refused.

The preflight fetches [the public feed](https://www.nextrazen.com/blog/feed) and checks that these two GUIDs still share 17 December 2026 14:10:36 UTC.

- [Azure Agent Grid](https://www.nextrazen.com/blog/azure-agent-grid-aks-workload-enrollment)
- [AWS Context](https://www.nextrazen.com/blog/aws-context-explained)

If the pair has left the feed or changed timestamps, the script stops before creating anything. To adapt it, choose a feed you control and update `FEED`, `IDS` and `STAMP` together. Use two different permanent GUIDs with the same second.

## Interpret the results

The script creates a randomly named group and namespace. The `feed` connection calls `ListFeedItems` three times through `dynamicInvoke`. Look at the two target IDs even if the total has increased since publication.

| UTC boundary | Expected target IDs |
| --- | ---: |
| 14:10:35 | 2 |
| 14:10:36 | 0 |
| 14:10:37 | 0 |

SQLite commits the first item, closes the database and reopens it. The exact restart adds zero. The earlier batch recovers the missing item, and replaying the same batch adds zero. The program reuses the captured response in memory for the local replays. There is no production job or automatic RSS trigger. A local unique key protects these rows only. For external side effects use a transactional outbox and an idempotent recipient.

## Cleanup

The program deletes its tagged test group including the namespace and connection in a finally block and checks that the group is absent. It refuses to delete a group with an unexpected tag or unknown resources returned by Azure. The local ledger lives in a temporary directory. If interrupted, use the same subscription and the 12-character lab ID printed before provisioning.

```bash
read -r -p "Lab ID from this run: " LAB_ID
python3 -B lab.py --subscription "$SUB" --cleanup "$LAB_ID"
az group exists --subscription "$SUB" --name "nx-rss-$LAB_ID"
```

The last command must return `false`. If deletion takes longer than the wait, check the group's activity log first. Never point a cleanup command at an unrelated group.

[Connector Namespace](https://learn.microsoft.com/en-us/azure/connector-namespace/connector-namespace-overview) · [RSS connector reference](https://learn.microsoft.com/en-us/connectors/rss/) · [Direct invocation](https://github.com/Azure/Connectors/blob/main/plugin/skills/connectors/references/direct-api.md) · [MIT license](LICENSE)
