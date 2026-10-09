from dataclasses import dataclass
from shlex import quote

from cassian.core.aws import build_ec2_client
from cassian.core.config import Settings
from cassian.placement.models import PlacementStrategyName, WorkerMarketType


@dataclass(slots=True)
class WorkerLaunchResult:
    instance_id: str
    instance_type: str
    market_type: str


class Ec2WorkerLauncher:
    def __init__(self, settings: Settings, client=None) -> None:
        self.settings = settings
        self.client = client or build_ec2_client(settings)

    def launch_worker(
        self,
        *,
        job_id: str,
        worker_generation: int,
        instance_type: str,
        market_type: WorkerMarketType,
        placement_strategy: PlacementStrategyName,
    ) -> WorkerLaunchResult:
        if not self.settings.ec2_worker_ami_id:
            raise ValueError("EC2_WORKER_AMI_ID is required for EC2 worker launches")
        if not self.settings.ec2_worker_artifact_s3_uri:
            raise ValueError(
                "EC2_WORKER_ARTIFACT_S3_URI is required for EC2 worker launches"
            )
        if not self.settings.ec2_worker_artifact_s3_uri.startswith("s3://"):
            raise ValueError("EC2_WORKER_ARTIFACT_S3_URI must start with s3://")
        if not self.settings.ec2_worker_instance_profile_name:
            raise ValueError(
                "EC2_WORKER_INSTANCE_PROFILE_NAME is required for EC2 worker launches"
            )

        network_interfaces = [
            {
                "DeviceIndex": 0,
                "AssociatePublicIpAddress": True,
            }
        ]

        if self.settings.ec2_worker_subnet_id:
            network_interfaces[0]["SubnetId"] = self.settings.ec2_worker_subnet_id

        if self.settings.ec2_worker_security_group_ids:
            network_interfaces[0]["Groups"] = (
                self.settings.ec2_worker_security_group_ids
            )

        request = {
            "ImageId": self.settings.ec2_worker_ami_id,
            "InstanceType": instance_type,
            "MinCount": 1,
            "MaxCount": 1,
            "IamInstanceProfile": {
                "Name": self.settings.ec2_worker_instance_profile_name,
            },
            "InstanceInitiatedShutdownBehavior": "terminate",
            "UserData": self._build_user_data(
                job_id=job_id,
                worker_generation=worker_generation,
                instance_type=instance_type,
                market_type=market_type,
                placement_strategy=placement_strategy,
            ),
            "TagSpecifications": [
                {
                    "ResourceType": "instance",
                    "Tags": [
                        {"Key": "Name", "Value": f"cassian-worker-{job_id.lower()}"},
                        {"Key": "CassianJobId", "Value": job_id},
                        {
                            "Key": "CassianWorkerGeneration",
                            "Value": str(worker_generation),
                        },
                        {
                            "Key": "CassianPlacementStrategy",
                            "Value": placement_strategy.value,
                        },
                        {
                            "Key": "CassianMarketType",
                            "Value": market_type.value,
                        },
                        {"Key": "CassianManaged", "Value": "true"},
                    ],
                }
            ],
            "NetworkInterfaces": network_interfaces,
        }

        if market_type == WorkerMarketType.SPOT:
            request["InstanceMarketOptions"] = {
                "MarketType": "spot",
                "SpotOptions": {
                    "SpotInstanceType": "one-time",
                    "InstanceInterruptionBehavior": "terminate",
                },
            }

        response = self.client.run_instances(**request)
        instance = response["Instances"][0]

        return WorkerLaunchResult(
            instance_id=instance["InstanceId"],
            instance_type=instance_type,
            market_type=market_type.value,
        )

    def terminate_worker(self, *, instance_id: str) -> None:
        self.client.terminate_instances(InstanceIds=[instance_id])

    def _build_user_data(
        self,
        *,
        job_id: str,
        worker_generation: int,
        instance_type: str,
        market_type: WorkerMarketType,
        placement_strategy: PlacementStrategyName,
    ) -> str:
        artifact_s3_uri = self.settings.ec2_worker_artifact_s3_uri
        if artifact_s3_uri is None:
            raise RuntimeError("Worker artifact URI is not configured")

        environment = {
            "CASSIAN_JOB_ID": job_id,
            "CASSIAN_WORKER_GENERATION": str(worker_generation),
            "CASSIAN_INSTANCE_TYPE": instance_type,
            "CASSIAN_MARKET_TYPE": market_type.value,
            "CASSIAN_PLACEMENT_STRATEGY": placement_strategy.value,
            "CASSIAN_WORKER_ARTIFACT_S3_URI": artifact_s3_uri,
            "AWS_REGION": self.settings.aws_region or "",
            "AWS_DEFAULT_REGION": self.settings.aws_region or "",
            "JOB_BACKEND": self.settings.job_backend,
            "DYNAMODB_JOB_TABLE": self.settings.dynamodb_job_table or "",
            "CHECKPOINT_BACKEND": self.settings.checkpoint_backend,
            "QUEUE_BACKEND": self.settings.queue_backend,
            "S3_CHECKPOINT_BUCKET": self.settings.s3_checkpoint_bucket or "",
            "S3_CHECKPOINT_PREFIX": self.settings.s3_checkpoint_prefix,
            "SQS_QUEUE_URL": self.settings.sqs_queue_url or "",
        }

        environment_lines = "\n".join(
            f"{key}={quote(str(value))}" for key, value in environment.items()
        )

        return f"""#!/bin/bash
set -euxo pipefail
exec > >(tee -a /var/log/cassian-bootstrap.log /dev/console | logger -t cassian-bootstrap) 2>&1

trap 'shutdown -h now' EXIT

install -d -m 0755 /etc/cassian
install -d -m 0755 /opt/cassian

cat > /etc/cassian/worker.env <<'EOF'
{environment_lines}
EOF

set -a
. /etc/cassian/worker.env
set +a

dnf install -y unzip

if ! command -v aws >/dev/null 2>&1; then
    dnf install -y awscli2
fi

export HOME=/root
curl -LsSf https://astral.sh/uv/install.sh | sh
export PATH="$HOME/.local/bin:$PATH"

aws s3 cp "$CASSIAN_WORKER_ARTIFACT_S3_URI" /tmp/cassian.zip
unzip -q /tmp/cassian.zip -d /opt/cassian

cd /opt/cassian
uv sync --frozen --no-dev
uv run cassian-worker
"""
