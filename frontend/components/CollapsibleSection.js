import React, { useState } from "react";
import { View, Text, Pressable, StyleSheet } from "react-native";
import { colors, spacing, typography } from "../theme";

export default function CollapsibleSection({ title, children, defaultOpen = false }) {
  const [open, setOpen] = useState(defaultOpen);

  return (
    <View style={styles.wrapper}>
      <Pressable style={styles.header} onPress={() => setOpen(!open)}>
        <Text style={styles.caret}>{open ? "▾" : "▸"}</Text>
        <Text style={styles.title}>{title}</Text>
      </Pressable>
      {open && <View style={styles.content}>{children}</View>}
    </View>
  );
}

const styles = StyleSheet.create({
  wrapper: { marginBottom: spacing.xs },
  header: { flexDirection: "row", alignItems: "center", paddingVertical: 6, gap: 6 },
  caret: { color: colors.accent, fontSize: 11, width: 12 },
  title: { ...typography.caption, color: colors.textSecondary, fontWeight: "600", letterSpacing: 0.3 },
  content: { paddingLeft: 18, paddingBottom: spacing.xs },
});