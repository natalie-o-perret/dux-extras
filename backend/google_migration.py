"""Google Authenticator's migration protobuf, decoded by the protobuf runtime."""

from google.protobuf import descriptor_pb2, descriptor_pool, message_factory

schema = descriptor_pb2.FileDescriptorProto(name="google_auth.proto", syntax="proto3")
otp = schema.message_type.add(name="OtpParameters")
for name, number, field_type in (
    ("secret", 1, 12),
    ("name", 2, 9),
    ("issuer", 3, 9),
    ("algorithm", 4, 5),
    ("digits", 5, 5),
    ("type", 6, 5),
    ("counter", 7, 3),
):
    otp.field.add(name=name, number=number, type=field_type, label=1)
payload = schema.message_type.add(name="MigrationPayload")
payload.field.add(name="otp_parameters", number=1, type=11, type_name=".OtpParameters", label=3)
for name, number in (("version", 2), ("batch_size", 3), ("batch_index", 4), ("batch_id", 5)):
    payload.field.add(name=name, number=number, type=5, label=1)
descriptor = descriptor_pool.DescriptorPool().Add(schema)
MigrationPayload = message_factory.GetMessageClass(
    descriptor.message_types_by_name["MigrationPayload"]
)
