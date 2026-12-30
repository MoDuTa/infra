"""Offline receiver contract. Only the local lab generates a delivery URL."""
TEAMS = ("infra", "backend")
LEVELS = ("warning", "critical")


def routing(lab=False, external_review=False):
    if lab and external_review:
        raise ValueError("isolated receivers only")
    children, receivers = [], [dict(name="disabled")]
    for team in TEAMS:
        for level in LEVELS:
            name = team+"-"+level
            children.append(dict(matchers=[f'team="{team}"', f'severity="{level}"'], receiver=name))
            target = dict(name=name)
            if lab:
                target["webhook_configs"] = [dict(send_resolved=True, url="http://receiver:8081/"+name,
                                                   timeout="2s", max_alerts=25)]
            if external_review:
                target["discord_configs"] = [dict(send_resolved=True, webhook_url_file="/run/notify/"+name,
                    title='[{{ .Status }}] {{ .GroupLabels.service }} · {{ .GroupLabels.severity }}',
                    message='{{ range .Alerts }}{{ .Annotations.summary }} {{ .Labels.environment }} '
                    '{{ .Labels.namespace }} {{ .Labels.consumer_group }} {{ .Labels.topic }} '
                    '{{ .Annotations.value }} / {{ .Annotations.duration }} {{ .Labels.team }} '
                    '{{ .StartsAt | tz "Asia/Seoul" }} {{ if eq .Status "resolved" }}해제 '
                    '{{ .EndsAt | tz "Asia/Seoul" }}{{ end }} {{ .Annotations.action }} '
                    '{{ .Annotations.runbook_url }}{{ "\\n" }}{{ end }}')]
            receivers.append(target)
    keys = ["environment", "namespace", "service", "team", "consumer_group", "kind"]
    route = dict(receiver="disabled", group_by=keys+["alertname", "severity"],
                 group_wait="1s" if lab else "30s", group_interval="3s" if lab else "5m",
                 repeat_interval="30s" if lab else "4h", routes=children)
    return dict(route=route, receivers=receivers, inhibit_rules=[dict(
        source_matchers=['alertname="LagCritical"'], target_matchers=['alertname="Lag"'], equal=keys)])
