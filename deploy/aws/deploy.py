#!/usr/bin/env python3
"""
Idempotent AWS deployment script for ZuvoCloud WhatsApp Platform.

Provisions (in ap-south-1 by default):
  - Security groups & IAM roles
  - S3 deployment bucket (source archive)
  - ECR repositories (zuvo-ai-api, zuvo-ai-frontend)
  - AWS CodeBuild project (builds & pushes both Docker images)
  - RDS PostgreSQL 16 (db.t4g.micro, Single-AZ, 20 GB gp3)
  - ElastiCache Redis 7 (cache.t4g.micro, Single-node)
  - SSM Parameter Store (SecureString secrets — never logged)
  - Application Load Balancer + target groups (/api/* -> api, /* -> frontend)
  - Amazon CloudFront distribution (HTTPS termination via *.cloudfront.net)
  - CloudWatch log groups (7-day retention)
  - ECS Fargate cluster, task definitions, and services (api & frontend)

Usage:
    python deploy/aws/deploy.py
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import secrets
import sys
import time
import urllib.parse
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import boto3
from botocore.exceptions import ClientError

PROJECT_ROOT = Path(__file__).resolve().parents[2]
ENV_PATH = PROJECT_ROOT / ".env"
OUTPUTS_PATH = Path(__file__).resolve().parent / "outputs.json"

PREFIX = "zuvo-ai"
DEFAULT_REGION = "ap-south-1"

CF_CACHE_DISABLED_POLICY_ID = "4135ea2d-6df8-44a3-9df3-4b5a84be39ad"
CF_ALL_VIEWER_ORIGIN_POLICY_ID = "216adef6-5c7f-47e4-b989-5492eafa07d3"

DB_NAME = "zuvo_db"
DB_USERNAME = "zuvo_user"
DB_INSTANCE_ID = f"{PREFIX}-pg"
REDIS_CLUSTER_ID = f"{PREFIX}-redis"
CLUSTER_NAME = f"{PREFIX}-cluster"
CODEBUILD_PROJECT = f"{PREFIX}-build"
API_REPO = f"{PREFIX}-api"
FE_REPO = f"{PREFIX}-frontend"
API_SERVICE = f"{PREFIX}-api"
FE_SERVICE = f"{PREFIX}-frontend"
ALB_NAME = f"{PREFIX}-alb"
API_TG_NAME = f"{PREFIX}-api-tg"
FE_TG_NAME = f"{PREFIX}-fe-tg"
API_LOG_GROUP = f"/ecs/{PREFIX}-api"
FE_LOG_GROUP = f"/ecs/{PREFIX}-frontend"
BUILD_LOG_GROUP = f"/codebuild/{PREFIX}-build"

EXCLUDED_DIRS = {
    ".git",
    ".venv",
    "venv",
    "node_modules",
    "__pycache__",
    ".pytest_cache",
    ".skills",
    ".agents",
    "dist",
    "build",
}
EXCLUDED_FILES = {
    ".env",
    "zuvo_local.db",
    "outputs.json",
}
EXCLUDED_SUFFIXES = (".docx", ".pyc", ".pyo", ".db", ".sqlite", ".sqlite3")

ENV_SECRET_KEYS = [
    "META_VERIFY_TOKEN",
    "META_APP_SECRET",
    "META_SYSTEM_USER_TOKEN",
    "META_PHONE_NUMBER_ID",
    "META_WABA_ID",
    "META_API_VERSION",
    "REQUIRE_HMAC_VERIFICATION",
]


def log(msg: str) -> None:
    ts = time.strftime("%H:%M:%S")
    print(f"[{ts}] {msg}", flush=True)


def load_env(path: Path) -> Dict[str, str]:
    if not path.exists():
        raise FileNotFoundError(f".env file not found at {path}")
    env: Dict[str, str] = {}
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        env[k.strip()] = v.strip().strip('"').strip("'")
    return env


def make_session(env: Dict[str, str]) -> Tuple[boto3.Session, str, str]:
    region = env.get("AWS_DEFAULT_REGION") or env.get("AWS_REGION") or DEFAULT_REGION
    kwargs: Dict[str, Any] = {"region_name": region}
    if env.get("AWS_ACCESS_KEY_ID") and env.get("AWS_SECRET_ACCESS_KEY"):
        kwargs["aws_access_key_id"] = env["AWS_ACCESS_KEY_ID"]
        kwargs["aws_secret_access_key"] = env["AWS_SECRET_ACCESS_KEY"]
        if env.get("AWS_SESSION_TOKEN"):
            kwargs["aws_session_token"] = env["AWS_SESSION_TOKEN"]
    session = boto3.Session(**kwargs)
    ident = session.client("sts").get_caller_identity()
    account_id = ident["Account"]
    log(f"Authenticated as {ident['Arn']} (account={account_id}, region={region})")
    return session, account_id, region


def get_default_vpc_and_subnets(ec2) -> Tuple[str, List[str]]:
    vpcs = ec2.describe_vpcs(Filters=[{"Name": "isDefault", "Values": ["true"]}])["Vpcs"]
    if not vpcs:
        raise RuntimeError("No default VPC found in region.")
    vpc_id = vpcs[0]["VpcId"]

    subnets = ec2.describe_subnets(Filters=[{"Name": "vpc-id", "Values": [vpc_id]}])["Subnets"]
    # Pick one subnet per AZ (prefer default-for-az)
    by_az: Dict[str, dict] = {}
    for s in sorted(subnets, key=lambda x: (not x.get("DefaultForAz", False), x["SubnetId"])):
        az = s["AvailabilityZone"]
        if az not in by_az:
            by_az[az] = s
    selected = [s["SubnetId"] for s in by_az.values()]
    if len(selected) < 2:
        raise RuntimeError(f"Need at least 2 AZ subnets in VPC {vpc_id}, found {len(selected)}")
    log(f"Using default VPC {vpc_id} with {len(selected)} AZ subnets: {selected}")
    return vpc_id, selected


def ensure_security_group(ec2, vpc_id: str, name: str, description: str) -> str:
    resp = ec2.describe_security_groups(
        Filters=[
            {"Name": "vpc-id", "Values": [vpc_id]},
            {"Name": "group-name", "Values": [name]},
        ]
    )["SecurityGroups"]
    if resp:
        sg_id = resp[0]["GroupId"]
        return sg_id
    sg_id = ec2.create_security_group(GroupName=name, Description=description, VpcId=vpc_id)["GroupId"]
    ec2.create_tags(Resources=[sg_id], Tags=[{"Key": "Project", "Value": PREFIX}])
    log(f"Created security group {name} ({sg_id})")
    return sg_id


def ensure_sg_ingress_cidr(ec2, sg_id: str, port: int, cidr: str) -> None:
    try:
        ec2.authorize_security_group_ingress(
            GroupId=sg_id,
            IpPermissions=[
                {
                    "IpProtocol": "tcp",
                    "FromPort": port,
                    "ToPort": port,
                    "IpRanges": [{"CidrIp": cidr}],
                }
            ],
        )
    except ClientError as e:
        if e.response["Error"]["Code"] != "InvalidPermission.Duplicate":
            raise


def ensure_sg_ingress_sg(ec2, sg_id: str, port: int, source_sg_id: str) -> None:
    try:
        ec2.authorize_security_group_ingress(
            GroupId=sg_id,
            IpPermissions=[
                {
                    "IpProtocol": "tcp",
                    "FromPort": port,
                    "ToPort": port,
                    "UserIdGroupPairs": [{"GroupId": source_sg_id}],
                }
            ],
        )
    except ClientError as e:
        if e.response["Error"]["Code"] != "InvalidPermission.Duplicate":
            raise


def ensure_security_groups(ec2, vpc_id: str) -> Dict[str, str]:
    alb_sg = ensure_security_group(ec2, vpc_id, f"{PREFIX}-alb-sg", "ZuvoCloud ALB inbound HTTP")
    ecs_sg = ensure_security_group(ec2, vpc_id, f"{PREFIX}-ecs-sg", "ZuvoCloud ECS Fargate tasks")
    rds_sg = ensure_security_group(ec2, vpc_id, f"{PREFIX}-rds-sg", "ZuvoCloud RDS PostgreSQL")
    redis_sg = ensure_security_group(ec2, vpc_id, f"{PREFIX}-redis-sg", "ZuvoCloud ElastiCache Redis")

    ensure_sg_ingress_cidr(ec2, alb_sg, 80, "0.0.0.0/0")
    ensure_sg_ingress_sg(ec2, ecs_sg, 8000, alb_sg)
    ensure_sg_ingress_sg(ec2, ecs_sg, 80, alb_sg)
    ensure_sg_ingress_sg(ec2, rds_sg, 5432, ecs_sg)
    ensure_sg_ingress_sg(ec2, redis_sg, 6379, ecs_sg)

    log("Security groups configured.")
    return {"alb": alb_sg, "ecs": ecs_sg, "rds": rds_sg, "redis": redis_sg}


def ensure_log_group(logs, name: str, retention_days: int = 7) -> None:
    try:
        logs.create_log_group(logGroupName=name, tags={"Project": PREFIX})
        log(f"Created log group {name}")
    except ClientError as e:
        if e.response["Error"]["Code"] != "ResourceAlreadyExistsException":
            raise
    logs.put_retention_policy(logGroupName=name, retentionInDays=retention_days)


def ensure_role(iam, role_name: str, trust_service: str) -> str:
    assume_policy = json.dumps(
        {
            "Version": "2012-10-17",
            "Statement": [
                {
                    "Effect": "Allow",
                    "Principal": {"Service": trust_service},
                    "Action": "sts:AssumeRole",
                }
            ],
        }
    )
    try:
        role = iam.get_role(RoleName=role_name)["Role"]
        return role["Arn"]
    except ClientError as e:
        if e.response["Error"]["Code"] != "NoSuchEntity":
            raise
    role = iam.create_role(
        RoleName=role_name,
        AssumeRolePolicyDocument=assume_policy,
        Tags=[{"Key": "Project", "Value": PREFIX}],
    )["Role"]
    log(f"Created IAM role {role_name}")
    return role["Arn"]


def ensure_iam_roles(iam, account_id: str, region: str, bucket_name: str) -> Dict[str, str]:
    codebuild_role_name = f"{PREFIX}-codebuild-role"
    codebuild_arn = ensure_role(iam, codebuild_role_name, "codebuild.amazonaws.com")
    cb_policy = {
        "Version": "2012-10-17",
        "Statement": [
            {
                "Effect": "Allow",
                "Action": [
                    "logs:CreateLogGroup",
                    "logs:CreateLogStream",
                    "logs:PutLogEvents",
                ],
                "Resource": f"arn:aws:logs:{region}:{account_id}:log-group:{BUILD_LOG_GROUP}*",
            },
            {
                "Effect": "Allow",
                "Action": ["s3:GetObject", "s3:GetObjectVersion", "s3:GetBucketLocation"],
                "Resource": [f"arn:aws:s3:::{bucket_name}", f"arn:aws:s3:::{bucket_name}/*"],
            },
            {
                "Effect": "Allow",
                "Action": ["ecr:GetAuthorizationToken"],
                "Resource": "*",
            },
            {
                "Effect": "Allow",
                "Action": [
                    "ecr:BatchCheckLayerAvailability",
                    "ecr:CompleteLayerUpload",
                    "ecr:GetDownloadUrlForLayer",
                    "ecr:InitiateLayerUpload",
                    "ecr:PutImage",
                    "ecr:UploadLayerPart",
                    "ecr:BatchGetImage",
                ],
                "Resource": [
                    f"arn:aws:ecr:{region}:{account_id}:repository/{API_REPO}",
                    f"arn:aws:ecr:{region}:{account_id}:repository/{FE_REPO}",
                ],
            },
        ],
    }
    iam.put_role_policy(
        RoleName=codebuild_role_name,
        PolicyName=f"{PREFIX}-codebuild-policy",
        PolicyDocument=json.dumps(cb_policy),
    )

    exec_role_name = f"{PREFIX}-ecs-exec-role"
    exec_arn = ensure_role(iam, exec_role_name, "ecs-tasks.amazonaws.com")
    iam.attach_role_policy(
        RoleName=exec_role_name,
        PolicyArn="arn:aws:iam::aws:policy/service-role/AmazonECSTaskExecutionRolePolicy",
    )
    ssm_policy = {
        "Version": "2012-10-17",
        "Statement": [
            {
                "Effect": "Allow",
                "Action": ["ssm:GetParameters", "ssm:GetParameter"],
                "Resource": f"arn:aws:ssm:{region}:{account_id}:parameter/{PREFIX}/*",
            },
            {
                "Effect": "Allow",
                "Action": ["kms:Decrypt"],
                "Resource": "*",
                "Condition": {"StringEquals": {"kms:ViaService": f"ssm.{region}.amazonaws.com"}},
            },
        ],
    }
    iam.put_role_policy(
        RoleName=exec_role_name,
        PolicyName=f"{PREFIX}-ecs-ssm-policy",
        PolicyDocument=json.dumps(ssm_policy),
    )

    task_role_name = f"{PREFIX}-ecs-task-role"
    task_arn = ensure_role(iam, task_role_name, "ecs-tasks.amazonaws.com")

    log("IAM roles configured.")
    return {"codebuild": codebuild_arn, "ecs_exec": exec_arn, "ecs_task": task_arn}


def ensure_s3_bucket(s3, bucket_name: str, region: str) -> None:
    try:
        s3.head_bucket(Bucket=bucket_name)
    except ClientError:
        kwargs: Dict[str, Any] = {"Bucket": bucket_name}
        if region != "us-east-1":
            kwargs["CreateBucketConfiguration"] = {"LocationConstraint": region}
        s3.create_bucket(**kwargs)
        log(f"Created S3 bucket {bucket_name}")
    s3.put_public_access_block(
        Bucket=bucket_name,
        PublicAccessBlockConfiguration={
            "BlockPublicAcls": True,
            "IgnorePublicAcls": True,
            "BlockPublicPolicy": True,
            "RestrictPublicBuckets": True,
        },
    )


def ensure_ecr_repo(ecr, repo_name: str) -> str:
    try:
        resp = ecr.describe_repositories(repositoryNames=[repo_name])["repositories"]
        return resp[0]["repositoryUri"]
    except ClientError as e:
        if e.response["Error"]["Code"] != "RepositoryNotFoundException":
            raise
    repo = ecr.create_repository(
        repositoryName=repo_name,
        imageScanningConfiguration={"scanOnPush": False},
        tags=[{"Key": "Project", "Value": PREFIX}],
    )["repository"]
    log(f"Created ECR repository {repo_name}")
    return repo["repositoryUri"]


def build_source_zip_bytes() -> Tuple[bytes, str]:
    buf = io.BytesIO()
    h = hashlib.sha256()
    file_count = 0

    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for root, dirs, files in os.walk(PROJECT_ROOT):
            dirs[:] = sorted(d for d in dirs if d not in EXCLUDED_DIRS)
            for fname in sorted(files):
                if fname in EXCLUDED_FILES or fname.endswith(EXCLUDED_SUFFIXES):
                    continue
                fpath = Path(root) / fname
                rel = fpath.relative_to(PROJECT_ROOT).as_posix()
                data = fpath.read_bytes()
                zf.writestr(rel, data)
                h.update(rel.encode("utf-8"))
                h.update(data)
                file_count += 1

    payload = buf.getvalue()
    tag = h.hexdigest()[:12]
    log(f"Packaged {file_count} files into source archive ({len(payload) / 1024:.1f} KB, tag={tag})")
    return payload, tag


def ensure_rds(rds, subnets: List[str], rds_sg: str, ssm) -> None:
    # Ensure DB password parameter exists before creating RDS
    pw_param = f"/{PREFIX}/DB_PASSWORD"
    try:
        ssm.get_parameter(Name=pw_param, WithDecryption=True)
    except ClientError as e:
        if e.response["Error"]["Code"] != "ParameterNotFound":
            raise
        # Exclude URL-special chars to keep asyncpg DSN clean
        alphabet = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
        pw = "".join(secrets.choice(alphabet) for _ in range(28))
        ssm.put_parameter(Name=pw_param, Value=pw, Type="SecureString", Overwrite=False)
        log("Generated and stored RDS master password in SSM.")

    subnet_group = f"{PREFIX}-db-subnets"
    try:
        rds.describe_db_subnet_groups(DBSubnetGroupName=subnet_group)
    except ClientError as e:
        if e.response["Error"]["Code"] != "DBSubnetGroupNotFoundFault":
            raise
        rds.create_db_subnet_group(
            DBSubnetGroupName=subnet_group,
            DBSubnetGroupDescription="ZuvoCloud RDS subnet group",
            SubnetIds=subnets,
            Tags=[{"Key": "Project", "Value": PREFIX}],
        )
        log(f"Created DB subnet group {subnet_group}")

    try:
        rds.describe_db_instances(DBInstanceIdentifier=DB_INSTANCE_ID)
        log(f"RDS instance {DB_INSTANCE_ID} already exists.")
        return
    except ClientError as e:
        if e.response["Error"]["Code"] != "DBInstanceNotFound":
            raise

    pw = ssm.get_parameter(Name=pw_param, WithDecryption=True)["Parameter"]["Value"]
    rds.create_db_instance(
        DBInstanceIdentifier=DB_INSTANCE_ID,
        DBName=DB_NAME,
        DBInstanceClass="db.t4g.micro",
        Engine="postgres",
        EngineVersion="16",
        MasterUsername=DB_USERNAME,
        MasterUserPassword=pw,
        AllocatedStorage=20,
        StorageType="gp3",
        StorageEncrypted=True,
        VpcSecurityGroupIds=[rds_sg],
        DBSubnetGroupName=subnet_group,
        MultiAZ=False,
        PubliclyAccessible=False,
        AutoMinorVersionUpgrade=True,
        BackupRetentionPeriod=1,
        DeletionProtection=False,
        Tags=[{"Key": "Project", "Value": PREFIX}],
    )
    log(f"Initiated RDS PostgreSQL 16 creation ({DB_INSTANCE_ID}).")


def ensure_redis(elasticache, subnets: List[str], redis_sg: str) -> None:
    subnet_group = f"{PREFIX}-redis-subnets"
    try:
        elasticache.describe_cache_subnet_groups(CacheSubnetGroupName=subnet_group)
    except ClientError as e:
        if e.response["Error"]["Code"] != "CacheSubnetGroupNotFoundFault":
            raise
        elasticache.create_cache_subnet_group(
            CacheSubnetGroupName=subnet_group,
            CacheSubnetGroupDescription="ZuvoCloud Redis subnet group",
            SubnetIds=subnets,
            Tags=[{"Key": "Project", "Value": PREFIX}],
        )
        log(f"Created ElastiCache subnet group {subnet_group}")

    try:
        elasticache.describe_cache_clusters(CacheClusterId=REDIS_CLUSTER_ID)
        log(f"ElastiCache cluster {REDIS_CLUSTER_ID} already exists.")
        return
    except ClientError as e:
        if e.response["Error"]["Code"] != "CacheClusterNotFound":
            raise

    elasticache.create_cache_cluster(
        CacheClusterId=REDIS_CLUSTER_ID,
        Engine="redis",
        EngineVersion="7.1",
        CacheNodeType="cache.t4g.micro",
        NumCacheNodes=1,
        CacheSubnetGroupName=subnet_group,
        SecurityGroupIds=[redis_sg],
        Port=6379,
        Tags=[{"Key": "Project", "Value": PREFIX}],
    )
    log(f"Initiated ElastiCache Redis 7 creation ({REDIS_CLUSTER_ID}).")


def ensure_codebuild_and_run(
    codebuild,
    s3,
    logs,
    bucket_name: str,
    s3_key: str,
    role_arn: str,
    region: str,
    account_id: str,
    api_repo_uri: str,
    fe_repo_uri: str,
    image_tag: str,
) -> None:
    buildspec = f"""version: 0.2
phases:
  pre_build:
    commands:
      - echo "Logging into ECR..."
      - aws ecr get-login-password --region {region} | docker login --username AWS --password-stdin {account_id}.dkr.ecr.{region}.amazonaws.com
      - echo "Replacing frontend nginx.conf with AWS ALB-compatible config..."
      - cp deploy/aws/nginx.aws.conf frontend/nginx.conf
  build:
    commands:
      - echo "Building API image..."
      - docker build -t {api_repo_uri}:{image_tag} -t {api_repo_uri}:latest -f Dockerfile .
      - echo "Building Frontend image..."
      - docker build -t {fe_repo_uri}:{image_tag} -t {fe_repo_uri}:latest -f frontend/Dockerfile frontend
  post_build:
    commands:
      - echo "Pushing images to ECR..."
      - docker push {api_repo_uri}:{image_tag}
      - docker push {api_repo_uri}:latest
      - docker push {fe_repo_uri}:{image_tag}
      - docker push {fe_repo_uri}:latest
      - echo "Build and push completed."
"""
    project_cfg = dict(
        name=CODEBUILD_PROJECT,
        description="Builds and pushes ZuvoCloud API and Frontend Docker images",
        source={
            "type": "S3",
            "location": f"{bucket_name}/{s3_key}",
            "buildspec": buildspec,
        },
        artifacts={"type": "NO_ARTIFACTS"},
        environment={
            "type": "LINUX_CONTAINER",
            "image": "aws/codebuild/standard:7.0",
            "computeType": "BUILD_GENERAL1_SMALL",
            "privilegedMode": True,
        },
        serviceRole=role_arn,
        logsConfig={
            "cloudWatchLogs": {
                "status": "ENABLED",
                "groupName": BUILD_LOG_GROUP,
            }
        },
        tags=[{"key": "Project", "value": PREFIX}],
    )

    existing = codebuild.batch_get_projects(names=[CODEBUILD_PROJECT])["projects"]
    if existing:
        codebuild.update_project(**project_cfg)
        log(f"Updated CodeBuild project {CODEBUILD_PROJECT}")
    else:
        # IAM role propagation retry
        for attempt in range(10):
            try:
                codebuild.create_project(**project_cfg)
                log(f"Created CodeBuild project {CODEBUILD_PROJECT}")
                break
            except ClientError as e:
                if "not authorized to perform" in str(e) and attempt < 9:
                    time.sleep(3)
                    continue
                raise

    build_id = codebuild.start_build(projectName=CODEBUILD_PROJECT)["build"]["id"]
    log(f"Started CodeBuild build: {build_id}")

    while True:
        time.sleep(10)
        b = codebuild.batch_get_builds(ids=[build_id])["builds"][0]
        status = b["buildStatus"]
        phase = b.get("currentPhase", "")
        if status == "IN_PROGRESS":
            log(f"  CodeBuild status={status} phase={phase}")
            continue
        if status != "SUCCEEDED":
            log(f"CodeBuild FAILED with status={status}. Tail logs:")
            log_info = b.get("logs", {})
            stream = log_info.get("streamName")
            group = log_info.get("groupName", BUILD_LOG_GROUP)
            if stream:
                try:
                    ev = logs.get_log_events(
                        logGroupName=group,
                        logStreamName=stream,
                        startFromHead=False,
                        limit=120,
                    )["events"]
                    for item in ev:
                        print(f"    {item['message'].rstrip()}", flush=True)
                except Exception as le:
                    print(f"    (could not read logs: {le})", flush=True)
            raise RuntimeError(f"CodeBuild build {build_id} failed with status {status}")
        log(f"CodeBuild build succeeded ({build_id}).")
        return


def ensure_alb(elbv2, vpc_id: str, subnets: List[str], alb_sg: str) -> Dict[str, str]:
    # Target groups
    def get_or_create_tg(name: str, port: int, health_path: str) -> str:
        try:
            tgs = elbv2.describe_target_groups(Names=[name])["TargetGroups"]
            return tgs[0]["TargetGroupArn"]
        except ClientError as e:
            if e.response["Error"]["Code"] != "TargetGroupNotFound":
                raise
        tg = elbv2.create_target_group(
            Name=name,
            Protocol="HTTP",
            Port=port,
            VpcId=vpc_id,
            TargetType="ip",
            HealthCheckProtocol="HTTP",
            HealthCheckPath=health_path,
            HealthCheckIntervalSeconds=30,
            HealthCheckTimeoutSeconds=5,
            HealthyThresholdCount=2,
            UnhealthyThresholdCount=3,
            Matcher={"HttpCode": "200"},
            Tags=[{"Key": "Project", "Value": PREFIX}],
        )["TargetGroups"][0]
        log(f"Created target group {name}")
        return tg["TargetGroupArn"]

    api_tg_arn = get_or_create_tg(API_TG_NAME, 8000, "/api/v1/health")
    fe_tg_arn = get_or_create_tg(FE_TG_NAME, 80, "/")

    # ALB
    try:
        lbs = elbv2.describe_load_balancers(Names=[ALB_NAME])["LoadBalancers"]
        alb_arn = lbs[0]["LoadBalancerArn"]
        alb_dns = lbs[0]["DNSName"]
    except ClientError as e:
        if e.response["Error"]["Code"] != "LoadBalancerNotFound":
            raise
        lb = elbv2.create_load_balancer(
            Name=ALB_NAME,
            Subnets=subnets,
            SecurityGroups=[alb_sg],
            Scheme="internet-facing",
            Type="application",
            IpAddressType="ipv4",
            Tags=[{"Key": "Project", "Value": PREFIX}],
        )["LoadBalancers"][0]
        alb_arn = lb["LoadBalancerArn"]
        alb_dns = lb["DNSName"]
        log(f"Created ALB {ALB_NAME} ({alb_dns})")

    # Listener on HTTP:80
    listeners = elbv2.describe_listeners(LoadBalancerArn=alb_arn)["Listeners"]
    http_listeners = [l for l in listeners if l["Port"] == 80]
    if http_listeners:
        listener_arn = http_listeners[0]["ListenerArn"]
    else:
        listener_arn = elbv2.create_listener(
            LoadBalancerArn=alb_arn,
            Protocol="HTTP",
            Port=80,
            DefaultActions=[{"Type": "forward", "TargetGroupArn": fe_tg_arn}],
        )["Listeners"][0]["ListenerArn"]
        log("Created ALB HTTP:80 listener.")

    # Listener rules -> FastAPI
    existing_rules = elbv2.describe_rules(ListenerArn=listener_arn)["Rules"]
    existing_priorities = {int(r["Priority"]) for r in existing_rules if r["Priority"] != "default"}
    for priority, paths in [
        (10, ["/api/*"]),
        (20, ["/docs", "/docs/*"]),
        (30, ["/openapi.json"]),
        (40, ["/redoc"]),
    ]:
        if priority not in existing_priorities:
            elbv2.create_rule(
                ListenerArn=listener_arn,
                Priority=priority,
                Conditions=[{"Field": "path-pattern", "Values": paths}],
                Actions=[{"Type": "forward", "TargetGroupArn": api_tg_arn}],
            )
            log(f"Added ALB rule priority={priority} {paths} -> api")

    return {"alb_arn": alb_arn, "alb_dns": alb_dns, "api_tg_arn": api_tg_arn, "fe_tg_arn": fe_tg_arn}


def ensure_cloudfront(cf, account_id: str, alb_dns: str) -> Tuple[str, str]:
    comment = f"{PREFIX}-https-{account_id}"
    paginator = cf.get_paginator("list_distributions")
    for page in paginator.paginate():
        for dist in page.get("DistributionList", {}).get("Items", []):
            if dist.get("Comment") == comment:
                log(f"CloudFront distribution already exists: {dist['Id']} ({dist['DomainName']})")
                return dist["Id"], dist["DomainName"]

    origin_id = f"{PREFIX}-alb-origin"
    dist_config = {
        "CallerReference": f"{PREFIX}-cf-{account_id}",
        "Comment": comment,
        "Enabled": True,
        "PriceClass": "PriceClass_200",
        "Origins": {
            "Quantity": 1,
            "Items": [
                {
                    "Id": origin_id,
                    "DomainName": alb_dns,
                    "CustomOriginConfig": {
                        "HTTPPort": 80,
                        "HTTPSPort": 443,
                        "OriginProtocolPolicy": "http-only",
                        "OriginSslProtocols": {"Quantity": 1, "Items": ["TLSv1.2"]},
                        "OriginReadTimeout": 60,
                        "OriginKeepaliveTimeout": 5,
                    },
                }
            ],
        },
        "DefaultCacheBehavior": {
            "TargetOriginId": origin_id,
            "ViewerProtocolPolicy": "redirect-to-https",
            "AllowedMethods": {
                "Quantity": 7,
                "Items": ["GET", "HEAD", "OPTIONS", "PUT", "POST", "PATCH", "DELETE"],
                "CachedMethods": {"Quantity": 2, "Items": ["GET", "HEAD"]},
            },
            "Compress": True,
            "CachePolicyId": CF_CACHE_DISABLED_POLICY_ID,
            "OriginRequestPolicyId": CF_ALL_VIEWER_ORIGIN_POLICY_ID,
        },
        "ViewerCertificate": {
            "CloudFrontDefaultCertificate": True,
            "MinimumProtocolVersion": "TLSv1.2_2021",
        },
        "HttpVersion": "http2",
        "IsIPV6Enabled": True,
    }
    dist = cf.create_distribution(DistributionConfig=dist_config)["Distribution"]
    log(f"Initiated CloudFront distribution: {dist['Id']} ({dist['DomainName']})")
    return dist["Id"], dist["DomainName"]


def wait_for_rds(rds) -> str:
    log(f"Waiting for RDS instance {DB_INSTANCE_ID} to become available...")
    while True:
        db = rds.describe_db_instances(DBInstanceIdentifier=DB_INSTANCE_ID)["DBInstances"][0]
        status = db["DBInstanceStatus"]
        if status == "available":
            endpoint = db["Endpoint"]["Address"]
            log(f"RDS available at {endpoint}")
            return endpoint
        if status in ("failed", "incompatible-parameters", "incompatible-restore"):
            raise RuntimeError(f"RDS entered unexpected status: {status}")
        log(f"  RDS status={status}")
        time.sleep(15)


def wait_for_redis(elasticache) -> str:
    log(f"Waiting for ElastiCache cluster {REDIS_CLUSTER_ID} to become available...")
    while True:
        resp = elasticache.describe_cache_clusters(
            CacheClusterId=REDIS_CLUSTER_ID, ShowCacheNodeInfo=True
        )["CacheClusters"][0]
        status = resp["CacheClusterStatus"]
        if status == "available":
            nodes = resp.get("CacheNodes", [])
            endpoint = nodes[0]["Endpoint"]["Address"]
            log(f"ElastiCache Redis available at {endpoint}")
            return endpoint
        if status in ("create-failed", "incompatible-network"):
            raise RuntimeError(f"ElastiCache entered unexpected status: {status}")
        log(f"  ElastiCache status={status}")
        time.sleep(15)


def _ensure_generated_ssm_secret(ssm, key: str, length: int = 48) -> str:
    param_name = f"/{PREFIX}/{key}"
    try:
        return ssm.get_parameter(Name=param_name, WithDecryption=True)["Parameter"]["Value"]
    except ClientError as e:
        if e.response["Error"]["Code"] != "ParameterNotFound":
            raise
        val = secrets.token_urlsafe(length)
        ssm.put_parameter(Name=param_name, Value=val, Type="SecureString", Overwrite=False)
        log(f"Generated and stored {key} in SSM.")
        return val


def sync_ssm_parameters(
    ssm, env: Dict[str, str], account_id: str, region: str, rds_host: str, redis_host: str
) -> List[Dict[str, str]]:
    pw = ssm.get_parameter(Name=f"/{PREFIX}/DB_PASSWORD", WithDecryption=True)["Parameter"]["Value"]
    enc_pw = urllib.parse.quote_plus(pw)
    db_url = f"postgresql+asyncpg://{DB_USERNAME}:{enc_pw}@{rds_host}:5432/{DB_NAME}"
    redis_url = f"redis://{redis_host}:6379/0"

    jwt_secret = env.get("JWT_SECRET_KEY") or _ensure_generated_ssm_secret(ssm, "JWT_SECRET_KEY", 48)
    tok_enc_key = env.get("TOKEN_ENCRYPTION_KEY") or _ensure_generated_ssm_secret(ssm, "TOKEN_ENCRYPTION_KEY", 48)

    params: Dict[str, str] = {
        "DATABASE_URL": db_url,
        "REDIS_URL": redis_url,
        "JWT_SECRET_KEY": jwt_secret,
        "TOKEN_ENCRYPTION_KEY": tok_enc_key,
    }
    for k in ENV_SECRET_KEYS:
        val = env.get(k)
        if val is not None and val != "":
            params[k] = val

    secrets_refs: List[Dict[str, str]] = []
    for k, v in sorted(params.items()):
        name = f"/{PREFIX}/{k}"
        ssm.put_parameter(Name=name, Value=v, Type="SecureString", Overwrite=True)
        secrets_refs.append(
            {
                "name": k,
                "valueFrom": f"arn:aws:ssm:{region}:{account_id}:parameter{name}",
            }
        )
    log(f"Synced {len(secrets_refs)} SecureString parameters to SSM under /{PREFIX}/")
    return secrets_refs


def ensure_ecs_cluster(ecs) -> None:
    resp = ecs.describe_clusters(clusters=[CLUSTER_NAME])["clusters"]
    active = [c for c in resp if c["status"] == "ACTIVE"]
    if active:
        return
    ecs.create_cluster(
        clusterName=CLUSTER_NAME,
        settings=[{"name": "containerInsights", "value": "disabled"}],
        tags=[{"key": "Project", "value": PREFIX}],
    )
    log(f"Created ECS cluster {CLUSTER_NAME}")


def register_and_deploy_service(
    ecs,
    family: str,
    service_name: str,
    container_name: str,
    image: str,
    port: int,
    log_group: str,
    region: str,
    exec_role_arn: str,
    task_role_arn: Optional[str],
    subnets: List[str],
    ecs_sg: str,
    tg_arn: str,
    environment: List[Dict[str, str]],
    secrets_refs: List[Dict[str, str]],
) -> str:
    container_def: Dict[str, Any] = {
        "name": container_name,
        "image": image,
        "essential": True,
        "portMappings": [{"containerPort": port, "protocol": "tcp"}],
        "environment": environment,
        "secrets": secrets_refs,
        "logConfiguration": {
            "logDriver": "awslogs",
            "options": {
                "awslogs-group": log_group,
                "awslogs-region": region,
                "awslogs-stream-prefix": "ecs",
            },
        },
    }
    td_kwargs: Dict[str, Any] = dict(
        family=family,
        networkMode="awsvpc",
        requiresCompatibilities=["FARGATE"],
        cpu="256",
        memory="512",
        executionRoleArn=exec_role_arn,
        containerDefinitions=[container_def],
        tags=[{"key": "Project", "value": PREFIX}],
    )
    if task_role_arn:
        td_kwargs["taskRoleArn"] = task_role_arn
    td_arn = ecs.register_task_definition(**td_kwargs)["taskDefinition"]["taskDefinitionArn"]
    log(f"Registered task definition {td_arn}")

    existing = ecs.describe_services(cluster=CLUSTER_NAME, services=[service_name])["services"]
    active = [s for s in existing if s["status"] == "ACTIVE"]

    net_cfg = {
        "awsvpcConfiguration": {
            "subnets": subnets,
            "securityGroups": [ecs_sg],
            "assignPublicIp": "ENABLED",
        }
    }
    lb_cfg = [
        {
            "targetGroupArn": tg_arn,
            "containerName": container_name,
            "containerPort": port,
        }
    ]
    deploy_cfg = {
        "deploymentCircuitBreaker": {"enable": True, "rollback": True},
        "maximumPercent": 200,
        "minimumHealthyPercent": 100,
    }

    if active:
        ecs.update_service(
            cluster=CLUSTER_NAME,
            service=service_name,
            taskDefinition=td_arn,
            desiredCount=1,
            networkConfiguration=net_cfg,
            healthCheckGracePeriodSeconds=60,
            deploymentConfiguration=deploy_cfg,
            forceNewDeployment=True,
        )
        log(f"Updated ECS service {service_name}")
    else:
        ecs.create_service(
            cluster=CLUSTER_NAME,
            serviceName=service_name,
            taskDefinition=td_arn,
            desiredCount=1,
            launchType="FARGATE",
            networkConfiguration=net_cfg,
            loadBalancers=lb_cfg,
            healthCheckGracePeriodSeconds=60,
            deploymentConfiguration=deploy_cfg,
            tags=[{"key": "Project", "value": PREFIX}],
        )
        log(f"Created ECS service {service_name}")

    return td_arn


def wait_for_ecs_services(ecs, logs, services: List[str]) -> None:
    log(f"Waiting for ECS services to stabilize: {services}")
    waiter = ecs.get_waiter("services_stable")
    try:
        waiter.wait(
            cluster=CLUSTER_NAME,
            services=services,
            WaiterConfig={"Delay": 15, "MaxAttempts": 40},
        )
        log("All ECS services are stable!")
    except Exception as e:
        log(f"ECS services failed to stabilize: {e}")
        for svc in services:
            desc = ecs.describe_services(cluster=CLUSTER_NAME, services=[svc])["services"]
            if desc:
                log(f"  Service {svc} events:")
                for ev in desc[0].get("events", [])[:8]:
                    print(f"    {ev['createdAt']} {ev['message']}", flush=True)
        for lg in (API_LOG_GROUP, FE_LOG_GROUP):
            try:
                streams = logs.describe_log_streams(
                    logGroupName=lg, orderBy="LastEventTime", descending=True, limit=2
                ).get("logStreams", [])
                for st in streams:
                    log(f"  Recent logs from {lg}/{st['logStreamName']}:")
                    evs = logs.get_log_events(
                        logGroupName=lg,
                        logStreamName=st["logStreamName"],
                        startFromHead=False,
                        limit=40,
                    )["events"]
                    for ev in evs:
                        print(f"    {ev['message'].rstrip()}", flush=True)
            except Exception:
                pass
        raise


def wait_for_cloudfront(cf, dist_id: str) -> None:
    log(f"Waiting for CloudFront distribution {dist_id} to finish deploying...")
    while True:
        d = cf.get_distribution(Id=dist_id)["Distribution"]
        status = d["Status"]
        if status == "Deployed":
            log(f"CloudFront distribution {dist_id} is Deployed.")
            return
        log(f"  CloudFront status={status}")
        time.sleep(20)


def main() -> None:
    env = load_env(ENV_PATH)
    session, account_id, region = make_session(env)

    ec2 = session.client("ec2")
    iam = session.client("iam")
    s3 = session.client("s3")
    ecr = session.client("ecr")
    codebuild = session.client("codebuild")
    logs = session.client("logs")
    rds = session.client("rds")
    elasticache = session.client("elasticache")
    ssm = session.client("ssm")
    elbv2 = session.client("elbv2")
    cf = session.client("cloudfront")
    ecs = session.client("ecs")

    bucket_name = f"{PREFIX}-deploy-{account_id}-{region}"

    vpc_id, subnets = get_default_vpc_and_subnets(ec2)
    sgs = ensure_security_groups(ec2, vpc_id)

    ensure_log_group(logs, API_LOG_GROUP)
    ensure_log_group(logs, FE_LOG_GROUP)
    ensure_log_group(logs, BUILD_LOG_GROUP)

    roles = ensure_iam_roles(iam, account_id, region, bucket_name)
    ensure_s3_bucket(s3, bucket_name, region)
    api_repo_uri = ensure_ecr_repo(ecr, API_REPO)
    fe_repo_uri = ensure_ecr_repo(ecr, FE_REPO)

    # Kick off slow data-tier provisioning first so it runs in parallel with CodeBuild
    ensure_rds(rds, subnets, sgs["rds"], ssm)
    ensure_redis(elasticache, subnets, sgs["redis"])

    # ALB + CloudFront early so CF propagates in parallel too
    alb = ensure_alb(elbv2, vpc_id, subnets, sgs["alb"])
    cf_id, cf_domain = ensure_cloudfront(cf, account_id, alb["alb_dns"])

    # Package source archive and upload to S3
    zip_bytes, image_tag = build_source_zip_bytes()
    s3_key = f"source/{PREFIX}-{image_tag}.zip"
    s3.put_object(Bucket=bucket_name, Key=s3_key, Body=zip_bytes)
    log(f"Uploaded source archive to s3://{bucket_name}/{s3_key}")

    # Run CodeBuild (builds & pushes API + Frontend images)
    ensure_codebuild_and_run(
        codebuild=codebuild,
        s3=s3,
        logs=logs,
        bucket_name=bucket_name,
        s3_key=s3_key,
        role_arn=roles["codebuild"],
        region=region,
        account_id=account_id,
        api_repo_uri=api_repo_uri,
        fe_repo_uri=fe_repo_uri,
        image_tag=image_tag,
    )

    # Wait for RDS & Redis endpoints
    rds_host = wait_for_rds(rds)
    redis_host = wait_for_redis(elasticache)

    # Sync secrets into SSM Parameter Store
    api_secrets = sync_ssm_parameters(ssm, env, account_id, region, rds_host, redis_host)

    # ECS cluster + services
    ensure_ecs_cluster(ecs)

    api_env = [
        {"name": "APP_ENV", "value": "production"},
        {"name": "APP_DEBUG", "value": "false"},
        {"name": "PORT", "value": "8000"},
    ]
    register_and_deploy_service(
        ecs=ecs,
        family=f"{PREFIX}-api",
        service_name=API_SERVICE,
        container_name="api",
        image=f"{api_repo_uri}:{image_tag}",
        port=8000,
        log_group=API_LOG_GROUP,
        region=region,
        exec_role_arn=roles["ecs_exec"],
        task_role_arn=roles["ecs_task"],
        subnets=subnets,
        ecs_sg=sgs["ecs"],
        tg_arn=alb["api_tg_arn"],
        environment=api_env,
        secrets_refs=api_secrets,
    )
    register_and_deploy_service(
        ecs=ecs,
        family=f"{PREFIX}-frontend",
        service_name=FE_SERVICE,
        container_name="frontend",
        image=f"{fe_repo_uri}:{image_tag}",
        port=80,
        log_group=FE_LOG_GROUP,
        region=region,
        exec_role_arn=roles["ecs_exec"],
        task_role_arn=None,
        subnets=subnets,
        ecs_sg=sgs["ecs"],
        tg_arn=alb["fe_tg_arn"],
        environment=[],
        secrets_refs=[],
    )

    wait_for_ecs_services(ecs, logs, [API_SERVICE, FE_SERVICE])
    wait_for_cloudfront(cf, cf_id)

    app_url = f"https://{cf_domain}"
    outputs = {
        "region": region,
        "account_id": account_id,
        "image_tag": image_tag,
        "app_url": app_url,
        "health_url": f"{app_url}/api/v1/health",
        "webhook_url": f"{app_url}/api/v1/whatsapp/webhook",
        "alb_url": f"http://{alb['alb_dns']}",
        "cloudfront_distribution_id": cf_id,
        "ecs_cluster": CLUSTER_NAME,
        "rds_endpoint": rds_host,
        "redis_endpoint": redis_host,
    }
    OUTPUTS_PATH.write_text(json.dumps(outputs, indent=2), encoding="utf-8")

    print("\n" + "=" * 64)
    print("DEPLOYMENT COMPLETE")
    print("=" * 64)
    print(f"app_url     : {outputs['app_url']}")
    print(f"health_url  : {outputs['health_url']}")
    print(f"webhook_url : {outputs['webhook_url']}")
    print(f"alb_url     : {outputs['alb_url']}")
    print(f"outputs     : {OUTPUTS_PATH}")
    print("=" * 64, flush=True)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"\nERROR: {exc}", file=sys.stderr, flush=True)
        sys.exit(1)
