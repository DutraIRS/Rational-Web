#!/usr/bin/env bash
# Once: an Ubuntu machine with Docker, a fixed address, and the ports 22, 80 and 443 open.
set -euo pipefail
source "$(dirname "$0")/settings.sh"

group=$(aws ec2 create-security-group --group-name guestbook-machine --description "SSH, HTTP and HTTPS" \
    --vpc-id "$VPC" --query GroupId --output text)
for port in 22 80 443; do
    aws ec2 authorize-security-group-ingress --group-id "$group" --protocol tcp --port "$port" --cidr 0.0.0.0/0
done
aws ec2 import-key-pair --key-name guestbook --public-key-material "fileb://$HOME/.ssh/id_ed25519.pub"
ubuntu=/aws/service/canonical/ubuntu/server/24.04/stable/current/amd64/hvm/ebs-gp3/ami-id
machine=$(aws ec2 run-instances --image-id "resolve:ssm:$ubuntu" --instance-type t3.small --key-name guestbook \
    --subnet-id "${SUBNETS[0]}" --security-group-ids "$group" --user-data file://machine.sh \
    --block-device-mappings "DeviceName=/dev/sda1,Ebs={VolumeSize=20,VolumeType=gp3,Encrypted=true}" \
    --query "Instances[0].InstanceId" --output text)
aws ec2 wait instance-running --instance-ids "$machine"
read -r id address < <(aws ec2 allocate-address --query "[AllocationId,PublicIp]" --output text)
aws ec2 associate-address --instance-id "$machine" --allocation-id "$id"
echo "point your domain at $address"
