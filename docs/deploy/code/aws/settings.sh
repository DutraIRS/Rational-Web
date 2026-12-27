# The names every script uses. SERVICE and PROGRAM can be set from outside: the API of the static pages is
#   SERVICE=guestbook-api PROGRAM=api.py bash aws/release.sh
export AWS_REGION=us-east-1
export AWS_PAGER="" # print answers, do not open them in a pager
SERVICE=${SERVICE:-guestbook}
PROGRAM=${PROGRAM:-app.py}
ACCOUNT=$(aws sts get-caller-identity --query Account --output text)
REGISTRY=$ACCOUNT.dkr.ecr.$AWS_REGION.amazonaws.com
IMAGE=$REGISTRY/guestbook:$(git rev-parse --short HEAD)

# the default network that every account has in every region, without its one old zone where many services do not run
read -r VPC NETWORK < <(aws ec2 describe-vpcs --filters Name=is-default,Values=true \
    --query "Vpcs[0].[VpcId,CidrBlock]" --output text)
read -ra SUBNETS < <(aws ec2 describe-subnets --filters "Name=vpc-id,Values=$VPC" Name=default-for-az,Values=true \
    --query "Subnets[?AvailabilityZoneId!='use1-az3'].SubnetId" --output text)

secret() { aws secretsmanager describe-secret --secret-id "guestbook/$1" --query ARN --output text; }
