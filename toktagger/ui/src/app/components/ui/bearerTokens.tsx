"use client";
import { useCallback, useEffect, useState } from "react";
import {
  Button,
  ButtonGroup,
  Cell,
  Checkbox,
  CheckboxGroup,
  Column,
  Content,
  Dialog,
  DialogTrigger,
  Divider,
  Flex,
  Form,
  Heading,
  InlineAlert,
  Item,
  Picker,
  Row,
  TableBody,
  TableHeader,
  TableView,
  Text,
  TextField,
  ToastQueue,
  View,
} from "@adobe/react-spectrum";
import type { Key } from "@react-types/shared";
import Delete from "@spectrum-icons/workflow/Delete";
import { z } from "zod/v4";
import { BACKEND_API_URL, apiFetch, formatApiDetail } from "@/app/core";
import {
  BearerTokenCreatedSchema,
  BearerTokenSchema,
  TokenOperationSchema,
  type BearerToken,
} from "@/types";

const TOKENS_URL = `${BACKEND_API_URL}/users/me/tokens`;
const LIFETIME_OPTIONS = [
  { key: "7", label: "7 days" },
  { key: "30", label: "30 days" },
  { key: "90", label: "90 days" },
  { key: "365", label: "1 year" },
];

const formatDate = (value: string | null) =>
  value ? new Date(value).toLocaleString() : "Never";

const showError = (error: unknown) =>
  ToastQueue.negative(error instanceof Error ? error.message : "Error", {
    timeout: 2000,
  });

async function readError(res: Response, fallback: string): Promise<Error> {
  const body: unknown = await res.json().catch(() => null);
  return new Error(formatApiDetail(body, fallback));
}

export default function BearerTokens({ purpose }: { purpose: "api" | "mcp" }) {
  const [tokens, setTokens] = useState<BearerToken[]>([]);
  const [name, setName] = useState("");
  const [lifetime, setLifetime] = useState<Key>("30");
  const [scope, setScope] = useState<string[]>(["read"]);
  const [newToken, setNewToken] = useState<string | null>(null);

  const refresh = useCallback(async () => {
    const res = await apiFetch(`${TOKENS_URL}?purpose=${purpose}`);
    if (!res.ok) throw await readError(res, "Failed to load tokens");
    const parsed = z.array(BearerTokenSchema).safeParse(await res.json());
    if (!parsed.success) throw new Error("Unexpected token list");
    setTokens(parsed.data);
  }, [purpose]);

  useEffect(() => {
    refresh().catch(showError);
  }, [refresh]);

  const createToken = async () => {
    if (!name.trim() || scope.length === 0) return;
    try {
      const res = await apiFetch(TOKENS_URL, {
        method: "POST",
        body: JSON.stringify({
          name: name.trim(),
          purpose,
          scope,
          expires_in_days: Number(lifetime),
        }),
      });
      if (!res.ok) throw await readError(res, "Failed to create token");
      const parsed = BearerTokenCreatedSchema.safeParse(await res.json());
      if (!parsed.success) throw new Error("Unexpected token response");
      setNewToken(parsed.data.token);
      setName("");
      setScope(["read"]);
      await refresh();
    } catch (e) {
      showError(e);
    }
  };

  const revokeToken = async (tokenId: string, close: () => void) => {
    try {
      const res = await apiFetch(`${TOKENS_URL}/${tokenId}`, {
        method: "DELETE",
      });
      if (!res.ok) throw await readError(res, "Failed to revoke token");
      close();
      await refresh();
      ToastQueue.positive("Token revoked", { timeout: 2000 });
    } catch (e) {
      showError(e);
    }
  };

  const copyToken = async (token: string) => {
    try {
      await navigator.clipboard.writeText(token);
      ToastQueue.positive("Copied to the clipboard", { timeout: 2000 });
    } catch {
      ToastQueue.negative("Could not copy. Select the token and copy it.", {
        timeout: 2000,
      });
    }
  };

  return (
    <Flex direction="column" gap="size-150">
      <Heading level={1} margin={0}>
        {purpose.toUpperCase()} Tokens
      </Heading>
      {purpose === "api" ? (
        <Text>
          Scripts use an API token to call TokTagger as you. Send it in the
          header <code>Authorization: Bearer &lt;token&gt;</code>, or set{" "}
          <code>TOKTAGGER_API_TOKEN</code> for the TokTagger scripts.
        </Text>
      ) : (
        <Text>
          AI agents use an MCP token to call TokTagger as you. Configure your
          agent's MCP client with the HTTP header{" "}
          <code>Authorization: Bearer &lt;token&gt;</code>.
        </Text>
      )}

      {newToken && (
        <InlineAlert variant="positive" width="100%">
          <Heading>Copy your new token</Heading>
          <Content>
            <Flex direction="column" gap="size-100">
              <Text>TokTagger shows this token one time only.</Text>
              <TextField
                aria-label={`New ${purpose.toUpperCase()} Token`}
                value={newToken}
                isReadOnly
                width="100%"
                data-testid={`new-${purpose}-token`}
              />
              <Flex gap="size-100">
                <Button
                  aria-label={`Copy ${purpose.toUpperCase()} Token`}
                  variant="primary"
                  onPress={() => copyToken(newToken)}
                >
                  Copy
                </Button>
                <Button variant="secondary" onPress={() => setNewToken(null)}>
                  Done
                </Button>
              </Flex>
            </Flex>
          </Content>
        </InlineAlert>
      )}

      <Form
        aria-label={`Create ${purpose.toUpperCase()} Token`}
        onSubmit={(event) => {
          event.preventDefault();
          createToken();
        }}
      >
        <Flex gap="size-100" alignItems="end" wrap>
          <TextField
            label="Token name"
            value={name}
            onChange={setName}
            maxLength={100}
            isRequired
            flexGrow={1}
          />
          <Picker
            label="Expires after"
            selectedKey={lifetime}
            onSelectionChange={(key) => key !== null && setLifetime(key)}
            items={LIFETIME_OPTIONS}
            width="size-1600"
          >
            {(option) => <Item key={option.key}>{option.label}</Item>}
          </Picker>
          <View
            borderWidth="thin"
            borderColor="dark"
            borderRadius="medium"
            paddingX="size-150"
            paddingY="size-75"
            maxWidth="100%"
          >
            <CheckboxGroup
              label="Scopes"
              orientation="horizontal"
              value={scope}
              onChange={setScope}
            >
              {TokenOperationSchema.options.map((operation) => (
                <Checkbox key={operation} value={operation}>
                  {operation}
                </Checkbox>
              ))}
            </CheckboxGroup>
          </View>
          <Button
            type="submit"
            variant="accent"
            isDisabled={!name.trim() || scope.length === 0}
          >
            Create token
          </Button>
        </Flex>
      </Form>

      <TableView
        aria-label={`${purpose.toUpperCase()} Tokens`}
        selectionMode="none"
        renderEmptyState={() => (
          <Text>You have no {purpose.toUpperCase()} tokens.</Text>
        )}
        minHeight="size-2000"
      >
        <TableHeader>
          <Column key="name">Name</Column>
          <Column key="hint" width={90}>
            Ends in
          </Column>
          <Column key="scope">Scopes</Column>
          <Column key="expires_at">Expires</Column>
          <Column key="last_used_at">Last used</Column>
          <Column key="revoke" width={90}>
            Revoke
          </Column>
        </TableHeader>
        <TableBody items={tokens}>
          {(item) => (
            <Row key={item._id}>
              <Cell>{item.name}</Cell>
              <Cell>…{item.hint}</Cell>
              <Cell>{item.scope.join(", ")}</Cell>
              <Cell>{formatDate(item.expires_at)}</Cell>
              <Cell>{formatDate(item.last_used_at)}</Cell>
              <Cell>
                <DialogTrigger>
                  <Button aria-label={`Revoke ${item.name}`} variant="negative">
                    <Delete />
                  </Button>
                  {(close) => (
                    <Dialog>
                      <Heading>Revoke token</Heading>
                      <Divider />
                      <Content>
                        Revoke <strong>{item.name}</strong>? Scripts that use it
                        stop working.
                      </Content>
                      <ButtonGroup>
                        <Button variant="secondary" onPress={close}>
                          Cancel
                        </Button>
                        <Button
                          variant="negative"
                          onPress={() => revokeToken(item._id, close)}
                        >
                          Revoke
                        </Button>
                      </ButtonGroup>
                    </Dialog>
                  )}
                </DialogTrigger>
              </Cell>
            </Row>
          )}
        </TableBody>
      </TableView>
    </Flex>
  );
}
