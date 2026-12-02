"""Configure the S3 Vectors features required for hybrid evidence search.

The CloudFormation resource in ``stacks/02-s3-vectors.yaml`` creates the
vector bucket and index, but the available ``AWS::S3Vectors::Index``
properties do not express every setting this application needs: the bucket's
default index mode, the index's ``ENHANCED`` mode, and the metadata fields
used for BM25 full-text search.  Without those settings, the application
would have vector storage but not the hybrid retrieval behavior expected by
``lambda/tool_handler.py``.

CloudFormation invokes this Lambda through a ``Custom::S3VectorsEnhancedIndex``
resource after the bucket and index exist.  The handler applies the missing
settings through the S3 Vectors API, adds only text fields that are not already
configured, and reports completion back to CloudFormation.  This keeps the
configuration in the stack lifecycle while remaining safe to rerun during
updates.  It is packaged by ``cloudformation/sam_deploy.py`` as part of the
``02-s3-vectors`` stack; it is not an application request handler.
"""

from __future__ import annotations

import json
import urllib.request

import boto3


# The custom resource runs inside AWS Lambda, so the SDK client uses the
# deployment region and execution-role credentials supplied by Lambda.
client = boto3.client("s3vectors")


def _respond(event: dict, status: str, data: dict, reason: str | None = None) -> None:
    """Send the required success/failure response to CloudFormation.

    CloudFormation supplies a presigned ``ResponseURL`` and
    waits for this HTTPS PUT before it considers the resource operation
    finished.  Omitting this response would leave the stack waiting until the
    custom-resource timeout expires.
    """

    body = json.dumps(
        {
            "Status": status,
            "Reason": reason or "See CloudWatch Logs",
            "PhysicalResourceId": event.get("PhysicalResourceId", event["ResourceProperties"]["IndexArn"]),
            "StackId": event["StackId"],
            "RequestId": event["RequestId"],
            "LogicalResourceId": event["LogicalResourceId"],
            "Data": data,
        }
    ).encode("utf-8")
    request = urllib.request.Request(
        event["ResponseURL"], data=body, method="PUT")
    request.add_header("content-type", "")
    request.add_header("content-length", str(len(body)))
    urllib.request.urlopen(request).read()


def handler(event: dict, context: object) -> None:
    """Apply enhanced hybrid-search settings for one stack operation.

    Create and update events converge the remote index to the requested state:
    they set the default mode, correct the index mode if necessary, and add
    missing BM25 text-search fields.  Delete events intentionally perform no
    S3 Vectors mutation because the stack retains the bucket and index; they
    only acknowledge the CloudFormation operation.
    """

    props = event["ResourceProperties"]
    try:
        if event["RequestType"] != "Delete":
            vector_bucket_name = props["VectorBucketName"]
            index_name = props["IndexName"]
            # Set the bucket default before checking the concrete index so
            # future indexes in this bucket inherit the required mode too.
            client.put_vector_bucket_default_index_mode(
                vectorBucketName=vector_bucket_name,
                defaultIndexMode="ENHANCED",
            )
            index = client.get_index(
                vectorBucketName=vector_bucket_name, indexName=index_name)["index"]
            if index.get("indexMode") != "ENHANCED":
                # CloudFormation creates the physical index, while this
                # custom resource enforces the mode that enables hybrid
                # vector/full-text retrieval.
                client.update_index_mode(
                    vectorBucketName=vector_bucket_name,
                    indexName=index_name,
                    indexMode="ENHANCED",
                )

            requested_fields = [
                {"metadataKey": value.strip(), "language": "en"}
                for value in props["TextSearchFields"].split(",")
                if value.strip()
            ]
            index = client.get_index(
                vectorBucketName=vector_bucket_name, indexName=index_name)["index"]
            existing_fields = {
                field.get("metadataKey")
                for field in index.get("metadataConfiguration", {}).get("textSearchConfigurations", [])
            }
            fields_to_add = [
                field for field in requested_fields if field["metadataKey"] not in existing_fields]
            if fields_to_add:
                # The API accepts incremental additions.  Avoid re-adding
                # existing fields so retries remain safe and idempotent.
                client.update_metadata_configuration(
                    vectorBucketName=vector_bucket_name,
                    indexName=index_name,
                    add={"textSearchConfigurations": fields_to_add},
                )

            index = client.get_index(
                vectorBucketName=vector_bucket_name, indexName=index_name)["index"]
            configured = {
                field.get("metadataKey"): field.get("status")
                for field in index.get("metadataConfiguration", {}).get("textSearchConfigurations", [])
            }

        # A Delete event skips the API calls above but still needs a SUCCESS
        # response, otherwise CloudFormation cannot finish deleting the
        # custom-resource record.
        _respond(
            event,
            "SUCCESS",
            {
                "IndexMode": "ENHANCED",
                "TextSearchFields": props["TextSearchFields"],
                "TextSearchStatuses": json.dumps(configured if event["RequestType"] != "Delete" else {}),
            },
        )
    except Exception as exc:  # pragma: no cover - exercised by CloudFormation
        print(json.dumps({"error": str(exc), "event": event}))
        _respond(event, "FAILED", {}, str(exc))
