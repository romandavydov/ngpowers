// Opt-in NGPowers ReleaseVerdict v1 Pipeline template for Jenkins (Jenkinsfile)
// Zero mandatory NGPowers install inside build/deploy agents.
// Configure RBAC / Input approval step as the authoritative production authorization gate.

pipeline {
    agent { label 'release-fast-lane' }

    parameters {
        string(name: 'SERVICE_ID', defaultValue: 'orders-api', description: 'Target service identifier')
        string(name: 'NGP_SERVICES', defaultValue: '', description: 'Comma-separated services for single_pipeline batch mode')
        choice(name: 'TARGET_ENV', choices: ['stage', 'prod'], description: 'Target environment')
        string(name: 'NGP_COMMIT_SHA', defaultValue: '', description: 'Full commit SHA')
        string(name: 'NGP_ARTIFACT_DIGEST', defaultValue: '', description: 'Immutable artifact digest (sha256:...)')
        string(name: 'NGP_RELEASE_TAG', defaultValue: '', description: 'Optional release tag')
        string(name: 'NGP_TARGET_REF', defaultValue: '', description: 'Rollback target ref/digest')
        choice(name: 'NGP_TRIGGER_TYPE', choices: ['promote', 'rollback', 'hotfix'], description: 'Trigger type')
        string(name: 'NGP_APPROVAL_ID', defaultValue: '', description: 'NGPowers HITL correlation ID (audit metadata only)')
        string(name: 'NGP_RISK_SCORE', defaultValue: '', description: 'Pre-deploy risk score (0-100)')
        string(name: 'TASK_ID', defaultValue: '', description: 'Associated PDLC Task ID')
    }

    environment {
        NGP_STARTED_AT = ''
        NGP_STARTED_EPOCH = ''
    }

    stages {
        stage('Init Metadata') {
            steps {
                script {
                    env.NGP_STARTED_AT = sh(script: 'date -u +%Y-%m-%dT%H:%M:%SZ', returnStdout: true).trim()
                    env.NGP_STARTED_EPOCH = sh(script: 'date -u +%s', returnStdout: true).trim()
                }
            }
        }

        stage('Human Approval (Prod)') {
            when { expression { params.TARGET_ENV == 'prod' } }
            steps {
                // For self-hosted Jenkins, restrict `submitter:` to an authorized release-approver list/group
                // and verify BUILD_USER_ID via Build User Vars plugin (fail-closed) when automating triggers.
                input message: "Approve ${params.NGP_TRIGGER_TYPE} of ${params.NGP_SERVICES ?: params.SERVICE_ID} to prod (risk=${params.NGP_RISK_SCORE ?: 'n/a'})?"
            }
        }

        stage('Promote Artifact by Digest & Verify Rollout') {
            steps {
                sh '''
                    set -eu
                    echo "Replace with deterministic digest promotion (crane/skopeo/rsync + rollout status) for $SERVICE_ID -> $TARGET_ENV ($NGP_ARTIFACT_DIGEST, mode=$NGP_TRIGGER_TYPE)"
                '''
            }
        }
    }

    post {
        always {
            script {
                def resultMap = [SUCCESS: 'succeeded', FAILURE: 'failed', ABORTED: 'canceled', UNSTABLE: 'failed']
                env.NGP_FINAL_STATUS = resultMap[currentBuild.currentResult] ?: 'failed'
            }
            sh '''
                python3 - <<'PY'
                import json, os, time
                st = os.environ.get("NGP_FINAL_STATUS", "failed")
                now_ep = int(time.time())
                start_ep = int(os.environ.get("NGP_STARTED_EPOCH") or now_ep)
                risk_raw = os.environ.get("NGP_RISK_SCORE", "").strip()
                approval = None
                if os.environ.get("NGP_APPROVAL_ID") or risk_raw:
                    approval = {
                        "ngp_approval_id": os.environ.get("NGP_APPROVAL_ID", ""),
                        "ngp_risk_score": int(risk_raw) if risk_raw.isdigit() else None,
                        "mechanism": "manual_job" if os.environ.get("TARGET_ENV") == "prod" else "none",
                        "ci_approver": "",
                    }
                verdict = {
                    "schema_version": "1.0",
                    "release_id": f"jenkins:{os.environ.get('BUILD_NUMBER', '')}:{os.environ.get('TARGET_ENV', 'prod')}",
                    "mode": "single",
                    "trigger_type": os.environ.get("NGP_TRIGGER_TYPE", "promote"),
                    "env": os.environ.get("TARGET_ENV", "prod"),
                    "runtime_mode": "systemd",
                    "provider": "jenkins",
                    "run_id": os.environ.get("BUILD_NUMBER", ""),
                    "status": st,
                    "started_at": os.environ.get("NGP_STARTED_AT", ""),
                    "finished_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now_ep)),
                    "duration_sec": max(0, now_ep - start_ep),
                    "pipeline_url": os.environ.get("BUILD_URL", ""),
                    "job_url": os.environ.get("BUILD_URL", ""),
                    "approval": approval,
                    "services": [
                        {
                            "name": os.environ.get("SERVICE_ID", "app"),
                            "status": st,
                            "commit_sha": os.environ.get("NGP_COMMIT_SHA", ""),
                            "release_tag": os.environ.get("NGP_RELEASE_TAG", ""),
                            "artifact_digest": os.environ.get("NGP_ARTIFACT_DIGEST", ""),
                            "previous_digest": "",
                            "task_ids": [os.environ["TASK_ID"]] if os.environ.get("TASK_ID") else [],
                            "rollout_verified": st == "succeeded",
                            "verify_method": "healthz" if st == "succeeded" else "none",
                            "rollback_triggered": os.environ.get("NGP_TRIGGER_TYPE") == "rollback",
                            "rollback_status": "succeeded" if (os.environ.get("NGP_TRIGGER_TYPE") == "rollback" and st == "succeeded") else "not_required",
                            "error_summary": None,
                        }
                    ],
                    "error_summary": None,
                }
                with open("release-verdict.json", "w", encoding="utf-8") as fh:
                    json.dump(verdict, fh, separators=(",", ":"))
                print("NGP_RELEASE_VERDICT_V1:" + json.dumps(verdict, separators=(",", ":")))
                PY
            '''
            archiveArtifacts artifacts: 'release-verdict.json', fingerprint: true, allowEmptyArchive: true
        }
    }
}
