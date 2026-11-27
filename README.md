# Serverless vs. always-on: a break-even cost model

SEN421 Cloud Architecture and Services, Fall 2026, Topic 12 (Part B).

**Question:** at what average request rate does AWS Lambda behind an API Gateway HTTP API become more expensive than an always-on deployment, and how sensitive is that point to function memory, run time and the peak-to-average traffic ratio?

Compared options (AWS us-east-1, on-demand):

1. FaaS: HTTP API + Lambda (x86, 512 MB, 120 ms)
2. IaaS-1: one EC2 `t4g.small`, 8 GB gp3, one public IPv4
3. IaaS-HA: 2+ `t4g.small` in two AZs behind an ALB
4. CaaS: 2+ Fargate tasks (Arm, 0.5 vCPU, 1 GB) behind an ALB

## Run

```
pip install -r requirements.txt
python3 cost_model.py
```

It prints all tables and writes `out/fig_cost_curves.pdf`, `out/fig_sensitivity.pdf` and `out/results.json`.
The LaTeX report and slides are in `paper/`.

## Price sources (accessed 27 Nov 2026, us-east-1)

- AWS Lambda pricing: https://aws.amazon.com/lambda/pricing/
- Amazon API Gateway pricing: https://aws.amazon.com/api-gateway/pricing/
- Amazon EC2 On-Demand pricing: https://aws.amazon.com/ec2/pricing/on-demand/
- Amazon EBS pricing: https://aws.amazon.com/ebs/pricing/
- AWS Fargate pricing: https://aws.amazon.com/fargate/pricing/
- Elastic Load Balancing pricing: https://aws.amazon.com/elasticloadbalancing/pricing/
- Public IPv4 charge: https://aws.amazon.com/blogs/aws/new-aws-public-ipv4-address-charge-public-ip-insights/

## Assumptions

- 730 hours per month, USD without tax, free tiers excluded.
- 20 ms CPU per request on servers; peak hour = 3x the monthly average.
- `t4g.small` runs at its 20% per-vCPU baseline (20 req/s); a Fargate task at 60% of 0.5 vCPU (15 req/s).
- Always-on options are sized for the peak; HA options keep at least 2 instances.
- ALB LCUs = max(new connections / 25, GB processed per hour), 10 KB per request, no connection reuse.
- Database, data transfer out, logs and DNS are excluded (same for all options).
- Engineering time, cold starts and Savings Plans are not modeled.
