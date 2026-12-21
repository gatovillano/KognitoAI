// src/components/chat/ToolCallBlock.tsx
import React, { useEffect, useRef } from 'react';
import { View, Text, StyleSheet, Animated, Easing } from 'react-native';
import { Wrench, Cog, X } from 'lucide-react-native';

interface Props {
  part: {
    status?: 'start' | 'end' | 'error';
    tool_name?: string;
  };
  isDarkMode: boolean;
  theme: any;
}

export const ToolCallBlock: React.FC<Props> = ({ part, isDarkMode, theme }) => {
  const isPending = part.status === 'start' || !part.status;
  const isError = part.status === 'error';
  const rotation = useRef(new Animated.Value(0)).current;

  useEffect(() => {
    if (!isPending) {
      rotation.setValue(0);
      return;
    }
    const loop = Animated.loop(
      Animated.timing(rotation, {
        toValue: 1,
        duration: 1200,
        easing: Easing.linear,
        useNativeDriver: true,
      })
    );
    loop.start();
    return () => loop.stop();
  }, [isPending, rotation]);

  const spin = rotation.interpolate({
    inputRange: [0, 1],
    outputRange: ['0deg', '360deg'],
  });

  return (
    <View style={[
      styles.container,
      {
        backgroundColor: theme.primary + '08',
        borderColor: theme.primary + '20'
      }
    ]}>
      <View style={styles.iconContainer}>
        {isPending ? (
          <Animated.View style={{ transform: [{ rotate: spin }] }}>
            <Cog size={16} color={theme.primary} />
          </Animated.View>
        ) : isError ? (
          <X size={16} color="#ef4444" />
        ) : (
          <Wrench size={16} color={theme.primary} />
        )}
      </View>
      <View style={styles.textContainer}>
        <Text style={[styles.toolText, { color: isError ? '#ef4444' : theme.primary }]}>
          {part.tool_name ? `Herramienta: ${part.tool_name}` : 'Ejecutando herramienta...'}
          {part.status === 'end' && ' - Completado'}
          {part.status === 'error' && ' - Falló'}
        </Text>
      </View>
    </View>
  );
};

const styles = StyleSheet.create({
  container: {
    flexDirection: 'row',
    alignItems: 'center',
    padding: 10,
    borderRadius: 14,
    borderWidth: 1,
    marginBottom: 12,
    gap: 12,
  },
  iconContainer: {
    width: 24,
    height: 24,
    justifyContent: 'center',
    alignItems: 'center',
  },
  textContainer: {
    flex: 1,
  },
  toolText: {
    fontSize: 12,
    fontWeight: '700',
    opacity: 0.8,
  }
});
