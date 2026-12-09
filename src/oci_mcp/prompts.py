"""MCP prompts: named workflows that tell the model which tools to call, in which order.
Prompts never run anything themselves."""

from mcp.server.mcpserver import MCPServer


def register(mcp: MCPServer) -> None:
    @mcp.prompt()
    def safe_install(package: str) -> str:
        """Install a package safely: look it up, dry run, then confirm."""
        return (
            f"Install the apt package '{package}' safely.\n"
            f"1. Call apt_search and apt_show for '{package}' and summarize what it is.\n"
            f"2. Call apt_list_installed with name_contains='{package}' to see if it is already "
            "installed.\n"
            f"3. Call apt_install with package='{package}' and dry_run=true. Show me the plan, "
            "including any packages that would be added or removed.\n"
            "4. Ask me to confirm. Only after I say yes, call apt_install again with "
            "dry_run=false and confirm=true.\n"
            "5. Report whether now_installed is true."
        )

    @mcp.prompt()
    def safe_remove(package: str) -> str:
        """Remove a package safely: check it, dry run, then confirm."""
        return (
            f"Remove the apt package '{package}' safely.\n"
            f"1. Call apt_list_installed with name_contains='{package}' to confirm it is "
            "installed.\n"
            f"2. Call apt_remove with dry_run=true and show me every package that would be "
            "removed.\n"
            "3. Ask me to confirm. Only after I say yes, call apt_remove with dry_run=false and "
            "confirm=true."
        )

    @mcp.prompt()
    def open_port_checklist(port: int, reason: str, source: str = "") -> str:
        """Open a firewall port with checks for a listener and a narrow source."""
        scope = f" from {source}" if source else " from anywhere"
        return (
            f"I want to open TCP port {port}{scope}. Reason: {reason}.\n"
            "1. Call firewall_list_listening and tell me whether a service listens on that port.\n"
            "2. Call firewall_list_rules to see whether it is already open.\n"
            "3. If I did not give a source address, ask whether I want to restrict it.\n"
            f"4. Call firewall_open_port with port={port}, reason, and dry_run=true. Show me "
            "the command.\n"
            "5. After I confirm, call it again with dry_run=false and confirm=true, then call "
            "firewall_list_rules to verify."
        )

    @mcp.prompt()
    def disk_cleanup_report(path: str) -> str:
        """Find what uses disk space under a folder and propose cleanups, without deleting."""
        return (
            f"Create a disk cleanup report for {path}.\n"
            f"1. Call host_disk_usage for {path}.\n"
            f"2. Call host_dir_size for {path} with top_n=10, then again for each of the three "
            "largest folders.\n"
            "3. Use host_search_files to find '*.log', '*.old' and '*.tmp' files in them.\n"
            "4. Report the biggest items and suggest what could be cleaned up and why it is "
            "probably safe. Do not delete anything. This server has no delete tool."
        )

    @mcp.prompt()
    def find_and_summarize(path: str, topic: str) -> str:
        """Search a folder for a topic and summarize the findings."""
        return (
            f"Find everything about '{topic}' under {path} and summarize it.\n"
            f"1. Call host_search_files and host_search_content for '{topic}'.\n"
            "2. Read the most relevant files with host_read_file.\n"
            "3. Summarize what you found and list the file paths and line numbers."
        )

    @mcp.prompt()
    def deploy_pod(image: str, name: str, namespace: str) -> str:
        """Start a pod from an image and check that it runs."""
        return (
            f"Start a pod named '{name}' from image '{image}' in namespace '{namespace}'.\n"
            f"1. Call k8s_list_pods for '{namespace}' to check the name is free.\n"
            "2. Call k8s_run_pod with dry_run=true and show me the result.\n"
            "3. After I confirm, call it with dry_run=false and confirm=true.\n"
            "4. Call k8s_list_pods again. If the pod is not Running, call k8s_describe_pod and "
            "k8s_pod_logs and explain what is wrong."
        )

    @mcp.prompt()
    def restart_service(service: str) -> str:
        """Restart a service and verify it comes back."""
        return (
            f"Restart the service '{service}'.\n"
            f"1. Call app_status for '{service}' and app_logs with lines=30.\n"
            "2. Call app_restart with dry_run=true.\n"
            "3. After I confirm, call app_restart with dry_run=false and confirm=true.\n"
            "4. Call app_status and app_logs again. If it is not active, say what the logs show."
        )

    @mcp.prompt()
    def config_change(path: str, change: str) -> str:
        """Change a config file with a diff, validation and a way back."""
        return (
            f"Make this change to {path}: {change}\n"
            f"1. Call config_read for {path}. Secrets show as [REDACTED]. Never write that "
            "text back.\n"
            "2. Prepare the full new content.\n"
            "3. Call config_write with dry_run=true. Show me the diff and the validation result.\n"
            "4. After I confirm, call config_write with dry_run=false and confirm=true.\n"
            "5. Tell me the backup name so I can ask for config_restore if needed."
        )

    @mcp.prompt()
    def server_health_check() -> str:
        """Check the host, services, containers and the MCP server itself."""
        return (
            "Check the health of this server and report problems first.\n"
            "1. host_system_info for load, memory and uptime. host_list_mounts for disks above "
            "85% use.\n"
            "2. app_list_services with only_failed=true.\n"
            "3. docker_list_containers with all_containers=true. Note any that exited.\n"
            "4. k8s_list_pods for the default namespace. Note pods that are not Running or "
            "restart often.\n"
            "5. server_metrics for error rate, denied calls and auth failures.\n"
            "End with a short list of what needs attention, ordered by urgency."
        )

    @mcp.prompt()
    def cost_review(tenant_id: str, start_date: str, end_date: str) -> str:
        """Review Oracle Cloud cost for a period and suggest savings."""
        return (
            f"Review Oracle Cloud cost from {start_date} to {end_date} for tenancy {tenant_id}.\n"
            "1. Call oci_cost_summary grouped by service, then grouped by compartmentName.\n"
            "2. List the three biggest cost drivers.\n"
            "3. Call oci_list_instances and oci_list_volumes for the top compartments and point "
            "out stopped instances or large unattached volumes that still cost money.\n"
            "4. Suggest specific savings. Do not change anything."
        )

    @mcp.prompt()
    def audit_review(user: str = "") -> str:
        """Summarize recent actions and failed or denied calls."""
        who = f" for user '{user}'" if user else ""
        return (
            f"Review recent activity{who}.\n"
            f"1. Call audit_search{f' with user={user!r}' if user else ''} and limit=200.\n"
            "2. Group the entries by tool and status. Highlight state-changing calls, denied "
            "calls and errors.\n"
            "3. Call server_logs with level='warning' and mention auth failures or rate limits.\n"
            "4. Summarize anything unusual."
        )
