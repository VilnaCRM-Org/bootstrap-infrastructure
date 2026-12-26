import base64, boto3, sys
from botocore.exceptions import ClientError
r = lambda n: open("/s/" + n).read().strip()
c = boto3.client("s3", endpoint_url="https://s3.store.svc", region_name="auto", aws_access_key_id=r("id"), aws_secret_access_key=r("secret"), verify="/s/ca.crt")
k = base64.b64decode(r("sse-key")); s = dict(SSECustomerAlgorithm="AES256", SSECustomerKey=k)
def tally(bucket, **a):
    out = {}
    for page in c.get_paginator("list_objects_v2").paginate(Bucket=bucket):
        for o in page.get("Contents", []):
            try: c.get_object(Bucket=bucket, Key=o["Key"], **a)["Body"].read(1); v = "read"
            except ClientError as e: v = "refused " + e.response["Error"]["Code"]
            out[v] = out.get(v, 0) + 1
    return out
if sys.argv[1] == "mk":
    c.create_bucket(Bucket=sys.argv[2]); print("bucket", sys.argv[2])
elif sys.argv[1] == "try":
    c.put_object(Bucket="b", Key="x", Body=b"hello" * 1000, **s)
    m = c.create_multipart_upload(Bucket="b", Key="m", **s); p = b"a" * (5 << 20)
    e = [dict(PartNumber=i, ETag=c.upload_part(Bucket="b", Key="m", UploadId=m["UploadId"], PartNumber=i, Body=p, **s)["ETag"]) for i in (1, 2)]
    c.complete_multipart_upload(Bucket="b", Key="m", UploadId=m["UploadId"], MultipartUpload={"Parts": e})
    print("multipart equal:", c.get_object(Bucket="b", Key="m", **s)["Body"].read() == p * 2)
b = sys.argv[2]
if sys.argv[1] != "mk":
    print("without key:", tally(b)); print("wrong key:  ", tally(b, SSECustomerAlgorithm="AES256", SSECustomerKey=b"0" * 32)); print("right key:  ", tally(b, **s))
